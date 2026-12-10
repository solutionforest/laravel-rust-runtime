<?php

/**
 * Optional Laravel Octane adapter for the Rust IPC bridge.
 *
 * Only loaded when laravel/octane is installed and WEB_MODE resolves to octane.
 * Each request is handled by Laravel\Octane\Worker, which clones the booted
 * application, dispatches Octane's request lifecycle listeners, and resets the
 * sandbox afterwards. The Client implementation below translates between the
 * Rust length-prefixed JSON frames and Octane responses.
 */

use Illuminate\Foundation\Application;
use Illuminate\Http\Request;
use Laravel\Octane\Contracts\Client;
use Laravel\Octane\OctaneResponse;
use Laravel\Octane\RequestContext;
use Symfony\Component\HttpFoundation\BinaryFileResponse;
use Symfony\Component\HttpFoundation\StreamedResponse;

class IpcOctaneClient implements Client
{
    /** @var resource|null */
    public $socket = null;

    public $requestId = null;

    public bool $retiring = false;

    public bool $responded = false;

    /**
     * @param  resource  $socket
     */
    public function begin($socket, $requestId, bool $retiring): void
    {
        $this->socket = $socket;
        $this->requestId = $requestId;
        $this->retiring = $retiring;
        $this->responded = false;
    }

    public function marshalRequest(RequestContext $context): array
    {
        return [$context->data['laravelRequest'], $context];
    }

    public function respond(RequestContext $context, OctaneResponse $octaneResponse): void
    {
        $response = $octaneResponse->response;

        if ($response instanceof BinaryFileResponse) {
            $file = $response->getFile();
            $content = $file->isReadable() ? file_get_contents($file->getPathname()) : false;
        } elseif ($response instanceof StreamedResponse) {
            ob_start();
            $response->sendContent();
            $content = ob_get_clean();
        } else {
            $content = $response->getContent();
        }

        $headers = [];
        foreach ($response->headers->all() as $name => $values) {
            if (in_array(strtolower((string) $name), ['transfer-encoding', 'connection'], true)) {
                continue;
            }
            $headers[$name] = array_values($values);
        }

        $body = $content === false ? '' : $content;

        if ($octaneResponse->outputBuffer !== null && $octaneResponse->outputBuffer !== '') {
            $body = $octaneResponse->outputBuffer.$body;
        }

        $this->write([
            'id' => $this->requestId,
            'ok' => true,
            'status' => $response->getStatusCode(),
            'headers' => $headers,
            'body' => base64_encode($body),
            'retiring' => $this->retiring,
        ]);
    }

    public function error(Throwable $e, Application $app, Request $request, RequestContext $context): void
    {
        if ($this->responded) {
            return;
        }

        $this->write([
            'id' => $this->requestId,
            'ok' => false,
            'error' => $e::class.': '.$e->getMessage(),
            'retiring' => $this->retiring,
        ]);
    }

    /**
     * @param  array<string, mixed>  $payload
     */
    private function write(array $payload): void
    {
        $this->responded = true;
        $json = json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);

        if ($json !== false && is_resource($this->socket)) {
            @write_frame($this->socket, $json);
        }
    }
}

/**
 * Run the warm worker through Laravel Octane's request lifecycle.
 */
function run_octane_worker(
    string $appBase,
    string $socketPath,
    int $maxRequests,
    ?string $modeFile,
    string $modeDetail,
): void {
    $factory = new \Laravel\Octane\ApplicationFactory($appBase);
    $client = new IpcOctaneClient();
    $worker = new \Laravel\Octane\Worker($factory, $client);
    $worker->boot();

    /** @var \Illuminate\Foundation\Application $octaneApp */
    $octaneApp = $worker->application();

    if (is_string($modeFile) && $modeFile !== '') {
        @file_put_contents($modeFile, $modeDetail."\n");
    }

    fwrite(STDERR, "[web-worker] mode=octane ({$modeDetail}), booted max_requests={$maxRequests}\n");

    if (function_exists('pcntl_async_signals')) {
        pcntl_async_signals(true);
        pcntl_signal(SIGTERM, static function () use ($worker): void {
            $worker->terminate();
            exit(0);
        });
        pcntl_signal(SIGINT, static function () use ($worker): void {
            $worker->terminate();
            exit(0);
        });
    }

    $served = 0;

    while (true) {
        $socket = @stream_socket_client('unix://'.$socketPath, $errno, $errstr, 5);

        if ($socket === false) {
            fwrite(STDERR, "[web-worker] connect failed ({$errno}: {$errstr}), retrying\n");
            usleep(500_000);
            continue;
        }

        stream_set_blocking($socket, true);
        fwrite(STDERR, "[web-worker] connected, serving requests (octane)\n");

        while (true) {
            $header = read_exact($socket, 4);

            if ($header === false) {
                break;
            }

            $length = unpack('N', $header)[1];

            if ($length < 1 || $length > MAX_FRAME_BYTES) {
                break;
            }

            $payload = read_exact($socket, $length);

            if ($payload === false) {
                break;
            }

            $request = json_decode($payload, true);

            if (! is_array($request)) {
                write_frame($socket, json_encode(['ok' => false, 'error' => 'invalid request json']));
                continue;
            }

            $served++;
            $retiring = $maxRequests > 0 && $served >= $maxRequests;
            $requestId = $request['id'] ?? null;
            $temporaryFiles = [];
            $client->begin($socket, $requestId, $retiring);

            try {
                $laravelRequest = build_laravel_request($octaneApp, $request, $temporaryFiles);
                $context = new RequestContext(['laravelRequest' => $laravelRequest]);
                $worker->handle($laravelRequest, $context);

                if (! $client->responded) {
                    write_frame($socket, json_encode([
                        'id' => $requestId,
                        'ok' => false,
                        'error' => 'octane worker produced no response',
                        'retiring' => $retiring,
                    ]));
                }
            } catch (RequestTooLargeException $e) {
                write_frame($socket, json_encode([
                    'id' => $requestId,
                    'ok' => true,
                    'status' => 413,
                    'headers' => ['content-type' => ['text/plain; charset=utf-8']],
                    'body' => base64_encode($e->getMessage()),
                    'retiring' => $retiring,
                ]));
            } catch (Throwable $e) {
                fwrite(STDERR, '[web-worker] octane request error: '.$e::class.': '.$e->getMessage()."\n");

                if (! $client->responded) {
                    write_frame($socket, json_encode([
                        'id' => $requestId,
                        'ok' => false,
                        'error' => $e::class.': '.$e->getMessage(),
                        'retiring' => $retiring,
                    ]));
                }
            } finally {
                foreach ($temporaryFiles as $path) {
                    @unlink($path);
                }
            }

            if ($retiring) {
                fwrite(STDERR, "[web-worker] served {$served} requests, retiring (octane)\n");
                $worker->terminate();
                @fclose($socket);
                exit(0);
            }
        }

        @fclose($socket);
        usleep(250_000);
    }
}
