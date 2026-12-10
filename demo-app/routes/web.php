<?php

use App\Http\Controllers\DemoController;
use App\Http\Controllers\ResizeController;
use App\Http\Controllers\TestController;
use Illuminate\Support\Facades\Route;

Route::get('/', [DemoController::class, 'index']);
Route::post('/api/echo', [DemoController::class, 'echo']);
Route::get('/api/status', [DemoController::class, 'status']);
Route::post('/api/jobs/basic', [DemoController::class, 'dispatchBasic']);
Route::post('/api/jobs/retry', [DemoController::class, 'dispatchRetry']);
Route::post('/api/jobs/fail', [DemoController::class, 'dispatchFail']);
Route::post('/api/jobs/long', [DemoController::class, 'dispatchLong']);

Route::get('/api/resize/samples', [ResizeController::class, 'samples']);
Route::post('/api/jobs/resize', [ResizeController::class, 'dispatch']);
Route::get('/api/resize/export', [ResizeController::class, 'export']);
Route::get('/api/jobs/{id}', [ResizeController::class, 'show']);
Route::get('/api/jobs/{id}/thumbnail', [ResizeController::class, 'thumbnail']);

if (app()->environment() !== 'production') {
    Route::post('/test/login/{user}', [TestController::class, 'login']);
    Route::get('/test/me', [TestController::class, 'me']);
    Route::post('/test/locale/{locale}', [TestController::class, 'setLocale']);
    Route::get('/test/locale', [TestController::class, 'locale']);
    Route::get('/test/boom', [TestController::class, 'boom']);
    Route::post('/test/upload', [TestController::class, 'upload']);
    Route::post('/test/form', [TestController::class, 'form']);
    Route::get('/test/cookies', [TestController::class, 'cookies']);
    Route::get('/test/request', [TestController::class, 'requestInfo']);
}
