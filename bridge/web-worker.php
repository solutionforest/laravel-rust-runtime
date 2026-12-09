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
 */

const MAX_FRAME_BYTES = 32 * 1024 * 1024;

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
 * @param  array<string, mixed>  $request
 * @return array<string, mixed>
 */
function handle_request(\Illuminate\Contracts\Http\Kernel $kernel, \Illuminate\Foundation\Application $app, array $request): array
{
    $id = $request['id'] ?? null;

    try {
        $method = strtoupper((string) ($request['method'] ?? 'GET'));
        $uri = (string) ($request['uri'] ?? '/');
        $headers = is_array($request['headers'] ?? null) ? $request['headers'] : [];
        $body = isset($request['body']) ? base64_decode((string) $request['body'], true) : '';
        $body = $body === false ? '' : $body;

        $host = $headers['host'][0] ?? '127.0.0.1:8080';
        $fullUri = 'http://'.$host.$uri;

        $server = [
            'REQUEST_METHOD' => $method,
            'REQUEST_URI' => $uri,
            'SERVER_NAME' => '127.0.0.1',
            'SERVER_PORT' => '8080',
            'SERVER_PROTOCOL' => 'HTTP/1.1',
            'HTTP_HOST' => $host,
            'SCRIPT_NAME' => '/index.php',
            'SCRIPT_FILENAME' => $app->basePath('public/index.php'),
            'REMOTE_ADDR' => '127.0.0.1',
        ];

        $query = [];
        $parsed = parse_url($uri);
        if (is_array($parsed) && isset($parsed['query'])) {
            parse_str($parsed['query'], $query);
        }

        $laravelRequest = \Illuminate\Http\Request::create(
            $fullUri,
            $method,
            $query,
            [],
            [],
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

        $kernel->terminate($laravelRequest, $response);

        if (method_exists($app, 'forgetScopedInstances')) {
            $app->forgetScopedInstances();
        }

        return [
            'id' => $id,
            'ok' => true,
            'status' => $response->getStatusCode(),
            'headers' => $responseHeaders,
            'body' => base64_encode($content === false ? '' : $content),
        ];
    } catch (\Throwable $e) {
        fwrite(STDERR, '[web-worker] request error: '.$e::class.': '.$e->getMessage()."\n");

        return [
            'id' => $id,
            'ok' => false,
            'error' => $e::class.': '.$e->getMessage(),
        ];
    }
}

fwrite(STDERR, "[web-worker] booted, connecting to unix://{$socketPath}\n");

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

        $response = handle_request($kernel, $app, $request);
        $encoded = json_encode($response, JSON_UNESCAPED_SLASHES | JSON_INVALID_UTF8_SUBSTITUTE);

        if ($encoded === false || ! write_frame($socket, $encoded)) {
            break;
        }
    }

    @fclose($socket);
    usleep(250_000);
}
