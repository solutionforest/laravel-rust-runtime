<?php

use App\Models\Heartbeat;
use Illuminate\Foundation\Inspiring;
use Illuminate\Support\Facades\Artisan;
use Illuminate\Support\Facades\Schedule;

Artisan::command('inspire', function () {
    $this->comment(Inspiring::quote());
})->purpose('Display an inspiring quote');

// The scheduled task exercised by the demo: every minute Rust calls
// `php artisan schedule:run`, and Laravel runs this command once per minute.
Artisan::command('demo:heartbeat', function () {
    $heartbeat = Heartbeat::query()->firstOrNew(['id' => 1]);
    $heartbeat->count = (int) ($heartbeat->count ?? 0) + 1;
    $heartbeat->last_ran_at = now();
    $heartbeat->save();

    $this->info(sprintf('demo heartbeat count=%d at=%s', $heartbeat->count, $heartbeat->last_ran_at));
})->purpose('Record a scheduled heartbeat in the database');

$heartbeat = Schedule::command('demo:heartbeat')->everyMinute()->withoutOverlapping();
if (env('LARAVEL_RUNTIME_EXPECTED_DATABASE') !== null) {
    $heartbeat->onOneServer();
}
