<?php

namespace App\Http\Controllers;

use App\Jobs\FailingJob;
use App\Jobs\FlakyJob;
use App\Jobs\LongJob;
use App\Jobs\RecordJob;
use App\Models\Heartbeat;
use App\Models\JobEvent;
use App\Models\ResizeJob;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Queue;
use Illuminate\View\View;

class DemoController extends Controller
{
    public function index(): View
    {
        return view('dashboard', ['status' => $this->statusPayload()]);
    }

    public function status(): JsonResponse
    {
        return response()->json($this->statusPayload());
    }

    public function dispatchBasic(Request $request): JsonResponse
    {
        $label = (string) ($this->jsonInput($request)['label'] ?? 'basic');
        RecordJob::dispatch($label);

        return response()->json(['dispatched' => 'RecordJob', 'label' => $label]);
    }

    public function dispatchRetry(Request $request): JsonResponse
    {
        $label = (string) ($this->jsonInput($request)['label'] ?? 'retry');
        FlakyJob::dispatch($label);

        return response()->json(['dispatched' => 'FlakyJob', 'label' => $label]);
    }

    public function dispatchFail(Request $request): JsonResponse
    {
        $label = (string) ($this->jsonInput($request)['label'] ?? 'fail');
        FailingJob::dispatch($label);

        return response()->json(['dispatched' => 'FailingJob', 'label' => $label]);
    }

    public function dispatchLong(Request $request): JsonResponse
    {
        $seconds = (int) ($this->jsonInput($request)['seconds'] ?? 8);
        LongJob::dispatch($seconds);

        return response()->json(['dispatched' => 'LongJob', 'seconds' => $seconds]);
    }

    /**
     * Echo the request back so the smoke test can assert that the Rust HTTP ->
     * PHP IPC bridge preserves method, path, headers and JSON body.
     */
    public function echo(Request $request): JsonResponse
    {
        $keep = ['content-type', 'x-demo-token', 'accept'];
        $headers = [];

        foreach ($keep as $name) {
            if ($request->headers->has($name)) {
                $headers[$name] = $request->headers->get($name);
            }
        }

        return response()
            ->json([
                'method' => $request->method(),
                'path' => $request->path(),
                'query' => $request->query(),
                'headers' => $headers,
                'json' => $this->jsonInput($request),
            ])
            ->header('X-Bridge', 'rust-ipc-to-php-web-worker');
    }

    /**
     * @return array<string, mixed>
     */
    private function jsonInput(Request $request): array
    {
        if (! $request->isJson()) {
            return [];
        }

        $decoded = $request->json()->all();

        return is_array($decoded) ? $decoded : [];
    }

    /**
     * @return array<string, mixed>
     */
    private function statusPayload(): array
    {
        $pending = null;
        $pendingError = null;

        try {
            $pending = Queue::size(config('queue.connections.'.config('queue.default').'.queue', 'default'));
        } catch (\Throwable $e) {
            $pendingError = $e->getMessage();
        }

        $heartbeat = Heartbeat::query()->find(1);

        return [
            'ok' => true,
            'now' => now()->toIso8601String(),
            'queue' => [
                'connection' => config('queue.default'),
                'pending' => $pending,
                'error' => $pendingError,
            ],
            'counts' => [
                'events' => JobEvent::query()->count(),
                'done' => JobEvent::query()->where('status', 'done')->count(),
                'retrying' => JobEvent::query()->where('status', 'retrying')->count(),
                'failed' => JobEvent::query()->where('status', 'failed')->count(),
            ],
            'by_name' => JobEvent::query()
                ->selectRaw('name, status, count(*) as total, max(attempts) as attempts')
                ->groupBy('name', 'status')
                ->orderBy('name')
                ->get()
                ->toArray(),
            'failed_jobs' => DB::table('failed_jobs')->count(),
            'resize' => [
                'total' => ResizeJob::query()->count(),
                'queued' => ResizeJob::query()->where('status', 'queued')->count(),
                'processing' => ResizeJob::query()->where('status', 'processing')->count(),
                'done' => ResizeJob::query()->where('status', 'done')->count(),
                'failed' => ResizeJob::query()->where('status', 'failed')->count(),
            ],
            'heartbeat' => [
                'count' => $heartbeat?->count ?? 0,
                'last_ran_at' => $heartbeat?->last_ran_at?->toIso8601String(),
            ],
            'recent' => JobEvent::query()
                ->latest('id')
                ->limit(50)
                ->get()
                ->toArray(),
        ];
    }
}
