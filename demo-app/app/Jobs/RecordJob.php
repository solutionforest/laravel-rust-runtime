<?php

namespace App\Jobs;

use App\Models\JobEvent;
use Illuminate\Bus\Queueable;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Bus\Dispatchable;
use Illuminate\Queue\InteractsWithQueue;
use Illuminate\Queue\SerializesModels;

class RecordJob implements ShouldQueue
{
    use Dispatchable, InteractsWithQueue, Queueable, SerializesModels;

    public int $tries = 3;

    public function __construct(public string $label = 'basic')
    {
    }

    public function handle(): void
    {
        JobEvent::create([
            'name' => 'RecordJob',
            'label' => $this->label,
            'status' => 'done',
            'attempts' => $this->attempts(),
            'message' => 'Recorded by the native queue worker',
        ]);
    }
}
