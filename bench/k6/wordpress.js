import http from 'k6/http';
import { check } from 'k6';
import { Counter } from 'k6/metrics';

const BASE = __ENV.BASE_URL;
const SCENARIO = __ENV.SCENARIO || 'home';
const RATE = Number(__ENV.RATE || 10);
const DURATION = __ENV.DURATION || '12s';
const STATIC_PATH = __ENV.STATIC_PATH || '/wp-includes/css/dashicons.min.css';
const WORDS = (__ENV.WORDS || 'alpha,beta,gamma,delta,epsilon').split(',');

const timeouts = new Counter('wp_timeouts');

export const options = {
  summaryTrendStats: ['avg', 'min', 'max', 'p(50)', 'p(95)', 'p(99)'],
  scenarios: {
    [SCENARIO]: {
      executor: 'constant-arrival-rate',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: Math.max(50, Math.ceil(RATE / 50)),
      maxVUs: Math.max(500, Math.ceil(RATE / 5)),
    },
  },
};

export function setup() {
  if (SCENARIO !== 'admin') {
    return {};
  }

  const response = http.post(
    `${BASE}/wp-login.php`,
    {
      log: __ENV.WP_USER || 'admin',
      pwd: __ENV.WP_PASS || 'AdminPass123!',
      'wp-submit': 'Log In',
      redirect_to: `${BASE}/wp-admin/`,
      testcookie: '1',
    },
    { redirects: 0 },
  );

  const cookies = [];
  for (const [name, values] of Object.entries(response.cookies || {})) {
    for (const cookie of values) {
      cookies.push(`${name}=${cookie.value}`);
    }
  }

  return { cookie: cookies.join('; ') };
}

function pathForScenario(data) {
  switch (SCENARIO) {
    case 'static':
      return { path: STATIC_PATH, headers: {} };
    case 'php':
      return { path: '/bench-ping.php', headers: {} };
    case 'home':
      return { path: '/', headers: {} };
    case 'post':
      return {
        path: `/bench-post-${String(1 + Math.floor(Math.random() * 200)).padStart(3, '0')}/`,
        headers: {},
      };
    case 'api':
      return { path: '/wp-json/wp/v2/posts?per_page=10', headers: {} };
    case 'search':
      return {
        path: '/?s=' + encodeURIComponent(WORDS[Math.floor(Math.random() * WORDS.length)]),
        headers: {},
      };
    case 'admin':
      return {
        path: '/wp-admin/',
        headers: { Cookie: (data && data.cookie) || '' },
      };
    default:
      return { path: '/', headers: {} };
  }
}

export default function (data) {
  const target = pathForScenario(data);
  const response = http.get(`${BASE}${target.path}`, {
    headers: target.headers,
    tags: { name: SCENARIO },
  });

  check(response, { [`${SCENARIO} status is 200`]: (r) => r.status === 200 });

  if (response.status === 0 || (response.error && String(response.error).toLowerCase().includes('timeout'))) {
    timeouts.add(1);
  }
}

export function handleSummary(data) {
  return { [__ENV.SUMMARY_PATH || 'wordpress-summary.json']: JSON.stringify(data) };
}
