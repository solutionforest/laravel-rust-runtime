<?php

/**
 * Warm Laravel web worker.
 *
 * Boots the Laravel application once, then serves HTTP requests that the Rust
 * supervisor forwards over a Unix domain socket. Framing is a 4-byte big-endian
 * length prefix followed by a UTF-8 JSON document, with request/response bodies
 * base64 encoded so arbitrary bytes survive the JSON envelope.
 *
 * The worker deliberately shares the exact same Laravel bundle, external .env
 * and Redis/MySQL configuration as the native `queue:work` and `schedule:run`
 * children. It does not use `public/index.php`; it invokes the Laravel HTTP
 * kernel directly so the process can stay warm.
 *
 * Warm mode reuses the booted application between requests, so every request
 * must reset request-scoped state afterwards (auth guards, session store,
 * translator locale, cookie queue, URL generator request). See
 * reset_request_state() below.
 */

const MAX_FRAME_BYTES = 32 * 1024 * 1024;
const MAX_BODY_BYTES = 16 * 1024 * 1024;

$options = getopt('', ['socket:']);
$socketPath = $options['socket'] ?? getenv('WEB_SOCKET') ?: null;

if (! is_string($socketPath) || $socketPath === '') {
    fwrite(STDERR, "[web-worker] missing --socket\n");
    exit(1);
}

$appBase = dirname(__DIR__);
$autoload = $appBase.'/vendor/autoload.php';

if (! is_file($autoload)) {
    fwrite(STDERR, "[web-worker] missing vendor/autoload.php in {$appBase}\n");
    exit(1);
}

require $autoload;

/** @var \Illuminate\Foundation\Application $app */
$app = require $appBase.'/bootstrap/app.php';

/** @var \Illuminate\Contracts\Http\Kernel $kernel */
$kernel = $app->make(\Illuminate\Contracts\Http\Kernel::class);

// Warm the application container / providers once so requests are cheap.
$kernel->bootstrap();

// Capture the configured defaults before any request can change them; Laravel's
// setLocale() writes config('app.locale'), so resetting must use these values.
$defaultLocale = (string) config('app.locale', 'en');
$defaultFallbackLocale = (string) config('app.fallback_locale', $defaultLocale);

$maxRequests = (int) (getenv('WEB_MAX_REQUESTS') !== false ? getenv('WEB_MAX_REQUESTS') : 500);
if ($maxRequests < 0) {
    $maxRequests = 500;
}
$served = 0;

if (function_exists('pcntl_async_signals')) {
    pcntl_async_signals(true);
    pcntl_signal(SIGTERM, static function (): void {
        fwrite(STDERR, "[web-worker] SIGTERM, exiting\n");
        exit(0);
    });
    pcntl_signal(SIGINT, static function (): void {
        fwrite(STDERR, "[web-worker] SIGINT, exiting\n");
        exit(0);
    });
}

/**
 * Read exactly $length bytes or return false on clean EOF / error.
 */
function read_exact($stream, int $length): string|false
{
    $buffer = '';

    while (strlen($buffer) < $length) {
        $chunk = fread($stream, $length - strlen($buffer));

        if ($chunk === false || $chunk === '') {
            return false;
        }

        $buffer .= $chunk;
    }

    return $buffer;
}

function write_frame($stream, string $json): bool
{
    $payload = pack('N', strlen($json)).$json;
    $written = 0;
    $total = strlen($payload);

    while ($written < $total) {
        $chunk = fwrite($stream, substr($payload, $written));

        if ($chunk === false || $chunk === 0) {
            return false;
        }

        $written += $chunk;
    }

    return true;
}

/**
 * @param  array<string, mixed>  $headers
 * @return array<string, string>
 */
function parse_cookies(array $headers): array
{
    $header = $headers['cookie'][0] ?? '';

    if (! is_string($header) || trim($header) === '') {
        return [];
    }

    $cookies = [];

    foreach (explode(';', $header) as $pair) {
        $pair = trim($pair);

        if ($pair === '' || ! str_contains($pair, '=')) {
            continue;
        }

        [$name, $value] = explode('=', $pair, 2);
        $cookies[urldecode(trim($name))] = urldecode($value);
    }

    return $cookies;
}

/**
 * Parse an application/x-www-form-urlencoded body.
 *
 * @return array<string, mixed>
 */
function parse_urlencoded(string $body): array
{
    $parameters = [];
    parse_str($body, $parameters);

    return $parameters;
}

/**
 * Parse a multipart/form-data body into request fields and UploadedFile
 * instances. Files are written to a temporary directory that the caller removes
 * in a finally block. The Rust supervisor already enforces the 16 MiB body cap.
 *
 * @param  array<string, mixed>  $headers
 * @param  array<int, string>  $temporaryFiles  (out) paths to delete afterwards
 * @return array{0: array<string, mixed>, 1: array<string, mixed>}
 */
function parse_multipart(string $body, array $headers, array &$temporaryFiles): array
{
    $parameters = [];
    $files = [];
    $contentType = $headers['content-type'][0] ?? '';

    if (! is_string($contentType) || ! preg_match('/boundary=(?:"([^"]+)"|([^;]+))/i', $contentType, $match)) {
        return [$parameters, $files];
    }

    $boundaryValue = ($match[1] ?? '') !== '' ? $match[1] : trim($match[2] ?? '');
    $boundary = '--'.$boundaryValue;
    $parts = explode($boundary, $body);

    foreach ($parts as $part) {
        $part = ltrim($part, "\r\n");

        if ($part === '' || $part === '--' || str_starts_with($part, '--')) {
            continue;
        }

        $separator = strpos($part, "\r\n\r\n");

        if ($separator === false) {
            continue;
        }

        $rawHeaders = substr($part, 0, $separator);
        $data = substr($part, $separator + 4);

        if (str_ends_with($data, "\r\n")) {
            $data = substr($data, 0, -2);
        }

        $name = null;
        $filename = null;
        $mime = 'application/octet-stream';

        foreach (explode("\r\n", $rawHeaders) as $line) {
            if (stripos($line, 'content-disposition:') === 0) {
                if (preg_match('/name="([^"]*)"/i', $line, $found)) {
                    $name = $found[1];
                }
                if (preg_match('/filename="([^"]*)"/i', $line, $found)) {
                    $filename = $found[1];
                }
            } elseif (stripos($line, 'content-type:') === 0) {
                $mime = trim(substr($line, strlen('content-type:')));
            }
        }

        if ($name === null || $name === '') {
            continue;
        }

        if ($filename !== null) {
            $path = tempnam(sys_get_temp_dir(), 'bridge-upload-');

            if ($path === false) {
                throw new RuntimeException('cannot create upload temp file');
            }

            file_put_contents($path, $data);
            $temporaryFiles[] = $path;

            $uploaded = new \Illuminate\Http\UploadedFile($path, $filename, $mime, null, true);

            if (str_ends_with($name, '[]')) {
                $files[substr($name, 0, -2)][] = $uploaded;
            } else {
                $files[$name] = $uploaded;
            }
        } else {
            if (str_ends_with($name, '[]')) {
                $parameters[substr($name, 0, -2)][] = $data;
            } else {
                $parameters[$name] = $data;
            }
        }
    }

    return [$parameters, $files];
}

/**
 * Reset state that lives on the booted Laravel application between requests.
 * Called in a finally block so it also runs after exceptions.
 */
function reset_request_state(\Illuminate\Foundation\Application $app, string $defaultLocale, string $defaultFallbackLocale): void
{
    $run = static function (callable $callback): void {
        try {
            $callback();
        } catch (\Throwable $e) {
            fwrite(STDERR, '[web-worker] state reset error: '.$e::class.': '.$e->getMessage()."\n");
        }
    };

    $run(static function () use ($app): void {
        if ($app->bound('auth') && method_exists($app['auth'], 'forgetGuards')) {
            $app['auth']->forgetGuards();
        }
    });

    // Drop the resolved session store; the next request reloads it from its cookie.
    $run(static function () use ($app): void {
        if ($app->bound('session') && method_exists($app['session'], 'forgetDrivers')) {
            $app['session']->forgetDrivers();
        }
        $app->forgetInstance('session.store');
    });

    $run(static function () use ($app, $defaultLocale, $defaultFallbackLocale): void {
        $app['config']->set('app.locale', $defaultLocale);
        $app['config']->set('app.fallback_locale', $defaultFallbackLocale);
        $app->setLocale($defaultLocale);

        if ($app->bound('translator')) {
            $app['translator']->setLocale($defaultLocale);
            $app['translator']->setFallback($defaultFallbackLocale);
        }
    });

    $run(static function () use ($app): void {
        if ($app->bound('cookie') && method_exists($app['cookie'], 'flushQueuedCookies')) {
            $app['cookie']->flushQueuedCookies();
        }
    });

    $run(static function () use ($app): void {
        if ($app->bound('url') && method_exists($app['url'], 'setRequest')) {
            $app['url']->setRequest(\Illuminate\Http\Request::create('/'));
        }
    });

    $run(static function () use ($app): void {
        if (method_exists($app, 'forgetScopedInstances')) {
            $app->forgetScopedInstances();
        }
    });
}

/**
 * @param  array<string, mixed>  $request
 * @return array<string, mixed>
 */
function handle_request(\Illuminate\Contracts\Http\Kernel $kernel, \Illuminate\Foundation\Application $app, array $request, string $defaultLocale, string $defaultFallbackLocale): array
{
    $id = $request['id'] ?? null;
    $laravelRequest = null;
    $response = null;
    $temporaryFiles = [];

    try {
        $method = strtoupper((string) ($request['method'] ?? 'GET'));
        $uri = (string) ($request['uri'] ?? '/');
        $headers = is_array($request['headers'] ?? null) ? $request['headers'] : [];
        $body = isset($request['body']) ? base64_decode((string) $request['body'], true) : '';
        $body = $body === false ? '' : $body;

        if (strlen($body) > MAX_BODY_BYTES) {
            return [
                'id' => $id,
                'ok' => true,
                'status' => 413,
                'headers' => ['content-type' => ['text/plain; charset=utf-8']],
                'body' => base64_encode('request body too large'),
                'retiring' => false,
            ];
        }

        $host = $headers['host'][0] ?? '127.0.0.1:8080';
        $scheme = in_array(($request['scheme'] ?? 'http'), ['http', 'https'], true)
            ? (string) $request['scheme']
            : 'http';
        $clientIp = is_string($request['client_ip'] ?? null) && $request['client_ip'] !== ''
            ? (string) $request['client_ip']
            : '127.0.0.1';
        $fullUri = $scheme.'://'.$host.$uri;
        $cookies = parse_cookies($headers);

        $server = [
            'REQUEST_METHOD' => $method,
            'REQUEST_URI' => $uri,
            'REQUEST_SCHEME' => $scheme,
            'SERVER_NAME' => '127.0.0.1',
            'SERVER_PORT' => $scheme === 'https' ? '443' : '80',
            'SERVER_PROTOCOL' => 'HTTP/1.1',
            'HTTP_HOST' => $host,
            'SCRIPT_NAME' => '/index.php',
            'SCRIPT_FILENAME' => $app->basePath('public/index.php'),
            'REMOTE_ADDR' => $clientIp,
            'REMOTE_PORT' => '0',
            'HTTPS' => $scheme === 'https' ? 'on' : 'off',
        ];

        $query = [];
        $parsed = parse_url($uri);
        if (is_array($parsed) && isset($parsed['query'])) {
            parse_str($parsed['query'], $query);
        }

        $parameters = [];
        $files = [];
        $contentType = strtolower((string) ($headers['content-type'][0] ?? ''));

        if (str_starts_with($contentType, 'application/x-www-form-urlencoded')) {
            $parameters = parse_urlencoded($body);
        } elseif (str_starts_with($contentType, 'multipart/form-data')) {
            [$parameters, $files] = parse_multipart($body, $headers, $temporaryFiles);
        }

        $laravelRequest = \Illuminate\Http\Request::create(
            $fullUri,
            $method,
            $parameters,
            $cookies,
            $files,
            $server,
            $body,
        );

        foreach ($headers as $name => $values) {
            $name = strtolower((string) $name);

            if (in_array($name, ['content-length', 'connection', 'transfer-encoding'], true)) {
                continue;
            }

            $laravelRequest->headers->set($name, array_map('strval', (array) $values));
        }

        $response = $kernel->handle($laravelRequest);

        $responseHeaders = [];
        foreach ($response->headers->all() as $name => $values) {
            if (in_array(strtolower((string) $name), ['transfer-encoding', 'connection'], true)) {
                continue;
            }
            $responseHeaders[$name] = array_values($values);
        }

        // BinaryFileResponse (response()->file) streams from disk and returns an
        // empty getContent(); read the file so the IPC frame carries the bytes.
        if ($response instanceof \Symfony\Component\HttpFoundation\BinaryFileResponse) {
            $file = $response->getFile();
            $content = $file->isReadable() ? file_get_contents($file->getPathname()) : false;
        } else {
            $content = $response->getContent();
        }

        return [
            'id' => $id,
            'ok' => true,
            'status' => $response->getStatusCode(),
            'headers' => $responseHeaders,
            'body' => base64_encode($content === false ? '' : $content),
            'retiring' => false,
        ];
    } catch (\Throwable $e) {
        fwrite(STDERR, '[web-worker] request error: '.$e::class.': '.$e->getMessage()."\n");

        return [
            'id' => $id,
            'ok' => false,
            'error' => $e::class.': '.$e->getMessage(),
            'retiring' => false,
        ];
    } finally {
        if ($response !== null && $laravelRequest !== null) {
            try {
                $kernel->terminate($laravelRequest, $response);
            } catch (\Throwable $e) {
                fwrite(STDERR, '[web-worker] terminate error: '.$e::class.': '.$e->getMessage()."\n");
            }
        }

        reset_request_state($app, $defaultLocale, $defaultFallbackLocale);

        foreach ($temporaryFiles as $path) {
            @unlink($path);
        }
    }
}

fwrite(STDERR, "[web-worker] booted (max_requests={$maxRequests}), connecting to unix://{$socketPath}\n");

while (true) {
    $socket = @stream_socket_client('unix://'.$socketPath, $errno, $errstr, 5);

    if ($socket === false) {
        fwrite(STDERR, "[web-worker] connect failed ({$errno}: {$errstr}), retrying\n");
        usleep(500_000);
        continue;
    }

    stream_set_blocking($socket, true);
    fwrite(STDERR, "[web-worker] connected, serving requests\n");

    while (true) {
        $header = read_exact($socket, 4);

        if ($header === false) {
            break;
        }

        $length = unpack('N', $header)[1];

        if ($length < 1 || $length > MAX_FRAME_BYTES) {
            fwrite(STDERR, "[web-worker] invalid frame length {$length}, dropping connection\n");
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
        $response = handle_request($kernel, $app, $request, $defaultLocale, $defaultFallbackLocale);
        $response['retiring'] = $retiring;
        $encoded = json_encode($response, JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);

        if ($encoded === false || ! write_frame($socket, $encoded)) {
            break;
        }

        if ($retiring) {
            fwrite(STDERR, "[web-worker] served {$served} requests, retiring\n");
            @fclose($socket);
            exit(0);
        }
    }

    @fclose($socket);
    usleep(250_000);
}
