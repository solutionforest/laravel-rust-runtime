import http from 'k6/http';
import { check } from 'k6';
import { Counter, Trend } from 'k6/metrics';

const BASE = __ENV.BASE_URL;
const RATE = Number(__ENV.RATE || 4);
const DURATION = __ENV.DURATION || '20s';

const SAMPLES = [
  'landscape-1600x1200.jpg',
  'portrait-1200x1600.jpg',
  'wide-1920x1080.jpg',
  'square-1000x1000.jpg',
];

const dispatchMs = new Trend('resize_dispatch_ms');
const accepted = new Counter('resize_accepted');
const rejected = new Counter('resize_rejected');

export const options = {
  summaryTrendStats: ['avg', 'min', 'max', 'p(50)', 'p(95)', 'p(99)'],
  scenarios: {
    resize: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: Math.max(20, Math.ceil(RATE / 2)),
      maxVUs: Math.max(60, Math.ceil(RATE * 4)),
    },
  },
};

export default function () {
  const sample = SAMPLES[Math.floor(Math.random() * SAMPLES.length)];
  const res = http.post(
    `${BASE}/api/jobs/resize`,
    JSON.stringify({ sample }),
    { headers: { 'content-type': 'application/json' }, tags: { name: 'resize_dispatch' } },
  );

  dispatchMs.add(res.timings.duration);

  const ok = check(res, { 'status is 202': (r) => r.status === 202 });
  if (ok) {
    accepted.add(1);
  } else {
    rejected.add(1);
  }
}

export function handleSummary(data) {
  return { [__ENV.SUMMARY_PATH || 'resize-summary.json']: JSON.stringify(data) };
}
