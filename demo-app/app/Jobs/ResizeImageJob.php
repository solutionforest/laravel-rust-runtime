<?php

namespace App\Jobs;

use App\Models\ResizeJob;
use Illuminate\Bus\Queueable;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Bus\Dispatchable;
use Illuminate\Queue\InteractsWithQueue;
use Illuminate\Queue\SerializesModels;
use RuntimeException;
use Throwable;

/**
 * Resizes a fixed JPEG sample into a thumbnail using GD (bundled 2.1.0 in the
 * static PHP build), writes it to writable storage, and records queue/processing
 * timings on the resize_jobs row for benchmarking.
 */
class ResizeImageJob implements ShouldQueue
{
    use Dispatchable, InteractsWithQueue, Queueable, SerializesModels;

    public int $tries = 3;

    public int $backoff = 1;

    public int $timeout = 120;

    public function __construct(public string $jobId, public string $sample)
    {
    }

    public function handle(): void
    {
        $job = ResizeJob::query()->findOrFail($this->jobId);

        $startedMs = (int) floor(microtime(true) * 1000);
        $job->forceFill([
            'status' => 'processing',
            'started_ms' => $startedMs,
            'started_at' => now(),
        ])->save();

        $sourcePath = resource_path('samples/'.$this->sample);

        if (! is_file($sourcePath)) {
            throw new RuntimeException("sample not found: {$this->sample}");
        }

        $gdStarted = hrtime(true);

        $source = @imagecreatefromjpeg($sourcePath);

        if ($source === false) {
            throw new RuntimeException("cannot decode JPEG sample: {$this->sample}");
        }

        $sourceWidth = imagesx($source);
        $sourceHeight = imagesy($source);

        $maxDimension = max(1, (int) config('resize.max_dimension', 320));
        $scale = min($maxDimension / $sourceWidth, $maxDimension / $sourceHeight, 1.0);
        $thumbWidth = max(1, (int) round($sourceWidth * $scale));
        $thumbHeight = max(1, (int) round($sourceHeight * $scale));

        $thumb = imagecreatetruecolor($thumbWidth, $thumbHeight);
        imagecopyresampled($thumb, $source, 0, 0, 0, 0, $thumbWidth, $thumbHeight, $sourceWidth, $sourceHeight);

        $outputDir = storage_path('app/thumbnails');
        if (! is_dir($outputDir) && ! mkdir($outputDir, 0o775, true) && ! is_dir($outputDir)) {
            throw new RuntimeException("cannot create thumbnail dir: {$outputDir}");
        }

        $outputPath = $outputDir.DIRECTORY_SEPARATOR.$this->jobId.'.jpg';
        imagejpeg($thumb, $outputPath, (int) config('resize.quality', 82));

        $resizeMs = (int) round((hrtime(true) - $gdStarted) / 1_000_000);

        imagedestroy($thumb);
        imagedestroy($source);

        clearstatcache(true, $outputPath);

        $job->forceFill([
            'status' => 'done',
            'source_width' => $sourceWidth,
            'source_height' => $sourceHeight,
            'source_bytes' => filesize($sourcePath) ?: null,
            'thumb_width' => $thumbWidth,
            'thumb_height' => $thumbHeight,
            'thumb_bytes' => filesize($outputPath) ?: null,
            'resize_ms' => $resizeMs,
            'finished_ms' => (int) floor(microtime(true) * 1000),
            'finished_at' => now(),
            'error' => null,
        ])->save();
    }

    public function failed(Throwable $exception): void
    {
        ResizeJob::query()->whereKey($this->jobId)->update([
            'status' => 'failed',
            'error' => mb_substr($exception->getMessage(), 0, 1000),
            'finished_ms' => (int) floor(microtime(true) * 1000),
            'finished_at' => now(),
            'updated_at' => now(),
        ]);
    }
}
