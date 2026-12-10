<?php

use Illuminate\Foundation\Application;
use Illuminate\Foundation\Configuration\Exceptions;
use Illuminate\Foundation\Configuration\Middleware;

$app = Application::configure(basePath: dirname(__DIR__))
    ->withRouting(
        web: __DIR__.'/../routes/web.php',
        commands: __DIR__.'/../routes/console.php',
        health: '/up',
    )
    ->withMiddleware(function (Middleware $middleware): void {
        // The demo dispatches jobs from browser fetch() without a CSRF token.
        $middleware->validateCsrfTokens(except: ['api/*', 'test/*']);
    })
    ->withExceptions(function (Exceptions $exceptions): void {
        //
    })->create();

// External, mountable .env file supplied by the Rust supervisor.
// Loaded before the HTTP/console kernel bootstrappers run, so it behaves like
// the application's own .env while the extracted bundle stays immutable.
$envFile = getenv('APP_ENV_FILE');
if (is_string($envFile) && $envFile !== '' && is_file($envFile)) {
    $app->useEnvironmentPath(dirname($envFile));
    $app->loadEnvironmentFrom(basename($envFile));
}

// Writable Laravel storage kept outside the extracted (read-only) code bundle.
$storagePath = getenv('APP_STORAGE_PATH');
if (is_string($storagePath) && $storagePath !== '') {
    $app->useStoragePath($storagePath);
}

return $app;
