<?php

namespace App\Jobs;

use App\Models\JobEvent;
use Illuminate\Bus\Queueable;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Bus\Dispatchable;
use Illuminate\Queue\InteractsWithQueue;
use Illuminate\Queue\SerializesModels;

/**
 * A deliberately slow job used to prove that a long-running queue job does not
 * block the web path (web and queue run as separate PHP processes).
 */
class LongJob implements ShouldQueue
{
    use Dispatchable, InteractsWithQueue, Queueable, SerializesModels;

    public int $tries = 1;

    public int $timeout = 120;

    public function __construct(public int $seconds = 8)
    {
    }

    public function handle(): void
    {
        sleep($this->seconds);

        JobEvent::create([
            'name' => 'LongJob',
            'label' => 'long',
            'status' => 'done',
            'attempts' => $this->attempts(),
            'message' => "Slept for {$this->seconds}s without blocking web",
        ]);
    }
}
