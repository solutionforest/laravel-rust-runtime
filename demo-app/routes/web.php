<?php

use App\Http\Controllers\DemoController;
use Illuminate\Support\Facades\Route;

Route::get('/', [DemoController::class, 'index']);
Route::post('/api/echo', [DemoController::class, 'echo']);
Route::get('/api/status', [DemoController::class, 'status']);
Route::post('/api/jobs/basic', [DemoController::class, 'dispatchBasic']);
Route::post('/api/jobs/retry', [DemoController::class, 'dispatchRetry']);
Route::post('/api/jobs/fail', [DemoController::class, 'dispatchFail']);
Route::post('/api/jobs/long', [DemoController::class, 'dispatchLong']);
