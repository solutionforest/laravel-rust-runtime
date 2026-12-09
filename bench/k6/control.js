import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL;
const RATE = Number(__ENV.RATE || 25);
const DURATION = __ENV.DURATION || '15s';

export const options = {
  summaryTrendStats: ['avg', 'min', 'max', 'p(50)', 'p(95)', 'p(99)'],
  scenarios: {
    control: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: Math.max(10, Math.ceil(RATE / 5)),
      maxVUs: Math.max(50, Math.ceil(RATE * 2)),
    },
  },
};

export default function () {
  const res = http.post(
    `${BASE}/api/echo`,
    JSON.stringify({ ping: 'pong', t: Date.now() }),
    { headers: { 'content-type': 'application/json' }, tags: { name: 'echo' } },
  );

  check(res, { 'status is 200': (r) => r.status === 200 });
}

export function handleSummary(data) {
  return { [__ENV.SUMMARY_PATH || 'control-summary.json']: JSON.stringify(data) };
}
