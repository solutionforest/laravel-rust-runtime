<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Laravel + Rust runtime demo</title>
    <link rel="stylesheet" href="/assets/demo.css">
</head>
<body>
<main>
    <header>
        <h1>Laravel on Rust supervisor</h1>
        <p>
            One command starts <strong>Web + Queue + Schedule</strong> from a single Laravel ZIP.
            Web requests are served by a warm PHP worker over Rust&nbsp;&rarr;&nbsp;IPC; jobs are consumed
            by a separate native <code>queue:work</code> process; Rust triggers <code>schedule:run</code> every minute.
        </p>
    </header>

    <section class="grid">
        <div class="card">
            <div class="label">Queue connection</div>
            <div class="value" id="queue-connection">{{ $status['queue']['connection'] }}</div>
        </div>
        <div class="card">
            <div class="label">Pending jobs</div>
            <div class="value" id="queue-pending">{{ $status['queue']['pending'] ?? 'n/a' }}</div>
        </div>
        <div class="card">
            <div class="label">Jobs done</div>
            <div class="value" id="jobs-done">{{ $status['counts']['done'] }}</div>
        </div>
        <div class="card">
            <div class="label">Failed jobs table</div>
            <div class="value" id="failed-jobs">{{ $status['failed_jobs'] }}</div>
        </div>
        <div class="card">
            <div class="label">Scheduled heartbeat</div>
            <div class="value" id="heartbeat-count">{{ $status['heartbeat']['count'] }}</div>
            <div class="label" id="heartbeat-last">{{ $status['heartbeat']['last_ran_at'] ?? 'not yet' }}</div>
        </div>
    </section>

    <section class="actions">
        <button data-dispatch="/api/jobs/basic">Dispatch basic job</button>
        <button data-dispatch="/api/jobs/retry">Dispatch retry-then-succeed job</button>
        <button class="danger" data-dispatch="/api/jobs/fail">Dispatch failing job</button>
        <button data-dispatch="/api/jobs/long">Dispatch 8s long job</button>
    </section>

    <h2>Recent job events</h2>
    <table>
        <thead>
        <tr><th>#</th><th>Job</th><th>Status</th><th>Attempts</th><th>Message</th><th>When</th></tr>
        </thead>
        <tbody id="events-body">
        @foreach ($status['recent'] as $event)
            <tr>
                <td>{{ $event['id'] }}</td>
                <td>{{ $event['name'] }}</td>
                <td class="status-{{ $event['status'] }}">{{ $event['status'] }}</td>
                <td>{{ $event['attempts'] }}</td>
                <td>{{ $event['message'] }}</td>
                <td>{{ $event['created_at'] }}</td>
            </tr>
        @endforeach
        </tbody>
    </table>

    <h2>Raw status</h2>
    <pre id="raw-status">{{ json_encode($status, JSON_PRETTY_PRINT | JSON_UNESCAPED_SLASHES) }}</pre>
</main>

<script>
    async function refresh() {
        const response = await fetch('/api/status', { headers: { accept: 'application/json' } });
        const status = await response.json();
        set('queue-connection', status.queue.connection);
        set('queue-pending', status.queue.pending ?? 'n/a');
        set('jobs-done', status.counts.done);
        set('failed-jobs', status.failed_jobs);
        set('heartbeat-count', status.heartbeat.count);
        set('heartbeat-last', status.heartbeat.last_ran_at ?? 'not yet');
        document.getElementById('raw-status').textContent = JSON.stringify(status, null, 2);

        document.getElementById('events-body').innerHTML = status.recent.map((event) => `
            <tr>
                <td>${event.id}</td>
                <td>${event.name}</td>
                <td class="status-${event.status}">${event.status}</td>
                <td>${event.attempts}</td>
                <td>${escapeHtml(event.message ?? '')}</td>
                <td>${event.created_at}</td>
            </tr>
        `).join('');
    }

    function set(id, value) {
        document.getElementById(id).textContent = value;
    }

    function escapeHtml(value) {
        return value.replace(/[&<>"']/g, (c) => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
        }[c]));
    }

    document.querySelectorAll('button[data-dispatch]').forEach((button) => {
        button.addEventListener('click', async () => {
            button.disabled = true;
            try {
                await fetch(button.dataset.dispatch, {
                    method: 'POST',
                    headers: { 'content-type': 'application/json' },
                    body: JSON.stringify({ label: 'from-dashboard' }),
                });
                await refresh();
            } finally {
                button.disabled = false;
            }
        });
    });

    refresh();
    setInterval(refresh, 2000);
</script>
</body>
</html>
