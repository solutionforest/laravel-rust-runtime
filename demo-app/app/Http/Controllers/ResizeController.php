<?php

namespace App\Http\Controllers;

use App\Jobs\ResizeImageJob;
use App\Models\ResizeJob;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Carbon;
use Illuminate\Support\Str;

class ResizeController extends Controller
{
    /**
     * Dispatch a resize job. Returns 202 with the job id immediately; the Redis
     * queue worker does the GD work asynchronously.
     */
    public function dispatch(Request $request): JsonResponse
    {
        $samples = config('resize.samples');
        $requested = $request->input('sample');

        if ($requested !== null && ! in_array($requested, $samples, true)) {
            return response()->json([
                'error' => 'unknown sample',
                'samples' => $samples,
            ], 422);
        }

        $sample = $requested ?? $samples[array_rand($samples)];
        $sourcePath = resource_path('samples/'.$sample);
        $sourceInfo = @getimagesize($sourcePath);

        $id = (string) Str::uuid();
        $receivedMs = (int) floor(microtime(true) * 1000);

        $job = ResizeJob::query()->create([
            'id' => $id,
            'status' => 'queued',
            'sample' => $sample,
            'source_width' => $sourceInfo[0] ?? null,
            'source_height' => $sourceInfo[1] ?? null,
            'source_bytes' => is_file($sourcePath) ? filesize($sourcePath) : null,
            'received_ms' => $receivedMs,
            'received_at' => now(),
        ]);

        ResizeImageJob::dispatch($id, $sample);

        return response()->json([
            'job_id' => $job->id,
            'status' => $job->status,
            'sample' => $sample,
            'received_ms' => $receivedMs,
            'status_url' => '/api/jobs/'.$job->id,
            'thumbnail_url' => '/api/jobs/'.$job->id.'/thumbnail',
        ], 202);
    }

    public function show(string $id): JsonResponse
    {
        $job = ResizeJob::query()->find($id);

        if (! $job) {
            return response()->json(['error' => 'job not found'], 404);
        }

        return response()->json($this->jobPayload($job));
    }

    public function thumbnail(string $id)
    {
        $job = ResizeJob::query()->find($id);

        if (! $job) {
            return response()->json(['error' => 'job not found'], 404);
        }

        if ($job->status !== 'done') {
            return response()->json(['error' => 'thumbnail not ready', 'status' => $job->status], 409);
        }

        $path = storage_path('app/thumbnails/'.$job->id.'.jpg');

        if (! is_file($path)) {
            return response()->json(['error' => 'thumbnail file missing'], 404);
        }

        return response()->file($path, [
            'content-type' => 'image/jpeg',
            'cache-control' => 'no-store',
        ]);
    }

    public function samples(): JsonResponse
    {
        return response()->json(['samples' => config('resize.samples')]);
    }

    /**
     * Export all job rows (optionally since an ISO timestamp) so the benchmark
     * analysis can compute server-side queue/processing/end-to-end percentiles.
     */
    public function export(Request $request): JsonResponse
    {
        $query = ResizeJob::query()->orderBy('received_ms');

        if ($since = $request->query('since')) {
            try {
                $query->where('received_at', '>=', Carbon::parse($since));
            } catch (\Throwable) {
                return response()->json(['error' => 'invalid since timestamp'], 422);
            }
        }

        $jobs = $query->limit(100000)->get()->map(fn (ResizeJob $job) => $this->jobPayload($job));

        return response()->json([
            'count' => $jobs->count(),
            'jobs' => $jobs,
        ]);
    }

    /**
     * @return array<string, mixed>
     */
    private function jobPayload(ResizeJob $job): array
    {
        $queueWaitMs = null;
        if ($job->received_ms !== null && $job->started_ms !== null) {
            $queueWaitMs = max(0, $job->started_ms - $job->received_ms);
        }

        $totalMs = null;
        if ($job->received_ms !== null && $job->finished_ms !== null) {
            $totalMs = max(0, $job->finished_ms - $job->received_ms);
        }

        return [
            'job_id' => $job->id,
            'status' => $job->status,
            'sample' => $job->sample,
            'source_width' => $job->source_width,
            'source_height' => $job->source_height,
            'source_bytes' => $job->source_bytes,
            'thumb_width' => $job->thumb_width,
            'thumb_height' => $job->thumb_height,
            'thumb_bytes' => $job->thumb_bytes,
            'resize_ms' => $job->resize_ms,
            'queue_wait_ms' => $queueWaitMs,
            'total_ms' => $totalMs,
            'received_ms' => $job->received_ms,
            'started_ms' => $job->started_ms,
            'finished_ms' => $job->finished_ms,
            'received_at' => $job->received_at?->toIso8601String(),
            'started_at' => $job->started_at?->toIso8601String(),
            'finished_at' => $job->finished_at?->toIso8601String(),
            'error' => $job->error,
            'status_url' => '/api/jobs/'.$job->id,
            'thumbnail_url' => $job->status === 'done' ? '/api/jobs/'.$job->id.'/thumbnail' : null,
        ];
    }
}
