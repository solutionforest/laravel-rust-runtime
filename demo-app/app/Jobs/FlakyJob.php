<?php

namespace App\Jobs;

use App\Models\JobEvent;
use Illuminate\Bus\Queueable;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Bus\Dispatchable;
use Illuminate\Queue\InteractsWithQueue;
use Illuminate\Queue\SerializesModels;
use RuntimeException;

/**
 * Fails on the first two attempts and succeeds on the third. Demonstrates that
 * Laravel's native retry loop (tries + backoff) still works when the job is
 * consumed by the supervisor-managed `queue:work` process.
 */
class FlakyJob implements ShouldQueue
{
    use Dispatchable, InteractsWithQueue, Queueable, SerializesModels;

    public int $tries = 5;

    /** Seconds Laravel waits before retrying a released job. */
    public int $backoff = 1;

    public function __construct(public string $label = 'retry')
    {
    }

    public function handle(): void
    {
        $attempt = $this->attempts();

        JobEvent::create([
            'name' => 'FlakyJob',
            'label' => $this->label,
            'status' => 'retrying',
            'attempts' => $attempt,
            'message' => "Attempt {$attempt} failed on purpose",
        ]);

        if ($attempt < 3) {
            throw new RuntimeException("FlakyJob failed on attempt {$attempt}");
        }

        JobEvent::create([
            'name' => 'FlakyJob',
            'label' => $this->label,
            'status' => 'done',
            'attempts' => $attempt,
            'message' => 'Succeeded after retries',
        ]);
    }
}
