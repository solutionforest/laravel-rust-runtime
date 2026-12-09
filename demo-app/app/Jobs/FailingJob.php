<?php

namespace App\Jobs;

use App\Models\JobEvent;
use Illuminate\Bus\Queueable;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Bus\Dispatchable;
use Illuminate\Queue\InteractsWithQueue;
use Illuminate\Queue\SerializesModels;
use RuntimeException;
use Throwable;

/**
 * Always fails. Exhausts its single try and Laravel writes the payload to the
 * native `failed_jobs` table; the failed() hook records a JobEvent row.
 */
class FailingJob implements ShouldQueue
{
    use Dispatchable, InteractsWithQueue, Queueable, SerializesModels;

    public int $tries = 1;

    public function __construct(public string $label = 'fail')
    {
    }

    public function handle(): void
    {
        throw new RuntimeException('FailingJob always fails');
    }

    public function failed(Throwable $exception): void
    {
        JobEvent::create([
            'name' => 'FailingJob',
            'label' => $this->label,
            'status' => 'failed',
            'attempts' => $this->attempts(),
            'message' => $exception->getMessage(),
        ]);
    }
}
