// Orders API benchmark: fixed arrival rate, production traffic mix.
// RATE / DURATION can be overridden: k6 run -e RATE=500 -e DURATION=60s bench/k6/orders.js
import http from 'k6/http';
import { check } from 'k6';

const BASE = __ENV.BASE_URL || 'http://localhost:8000';
const RATE = parseInt(__ENV.RATE || '500', 10);
const DURATION = __ENV.DURATION || '60s';
const TIMEOUT = __ENV.TIMEOUT || '10s';
const ORDERS = parseInt(__ENV.N_ORDERS || '200000', 10);
const CUSTOMERS = parseInt(__ENV.N_CUSTOMERS || '20000', 10);
const PRODUCTS = parseInt(__ENV.N_PRODUCTS || '4000', 10);

export const options = {
  discardResponseBodies: true,
  scenarios: {
    warmup: {
      executor: 'constant-arrival-rate',
      exec: 'traffic',
      rate: Math.max(50, Math.floor(RATE / 5)),
      timeUnit: '1s',
      duration: '10s',
      preAllocatedVUs: 50,
      maxVUs: 400,
      tags: { phase: 'warmup' },
    },
    steady: {
      executor: 'constant-arrival-rate',
      exec: 'traffic',
      startTime: '10s',
      rate: RATE,
      timeUnit: '1s',
      duration: DURATION,
      preAllocatedVUs: 200,
      maxVUs: 1500,
      tags: { phase: 'steady' },
    },
  },
  summaryTrendStats: ['avg', 'med', 'p(90)', 'p(95)', 'p(99)', 'max'],
  thresholds: {
    'http_req_duration{phase:steady}': ['p(95)<100'],
    'http_req_duration{phase:steady,endpoint:get_order}': ['p(95)<100'],
    'http_req_duration{phase:steady,endpoint:customer_orders}': ['p(95)<100'],
    'http_req_duration{phase:steady,endpoint:create_quote}': ['p(95)<100'],
    'http_req_failed{phase:steady}': ['rate<0.01'],
    'dropped_iterations{scenario:steady}': ['count>=0'],
  },
};

const rand = (n) => Math.floor(Math.random() * n) + 1;
const sku = () => `SKU-${String(rand(PRODUCTS)).padStart(5, '0')}`;
// Order ids are skewed toward recent orders, like production reads.
const recentOrder = () => ORDERS - Math.floor(ORDERS * Math.pow(Math.random(), 3));

export function traffic() {
  const r = Math.random();
  if (r < 0.5) {
    const res = http.get(`${BASE}/orders/${recentOrder()}`, { timeout: TIMEOUT, tags: { endpoint: 'get_order', name: 'GET /orders/{id}' } });
    check(res, { 'order 200': (x) => x.status === 200 });
  } else if (r < 0.7) {
    const res = http.get(`${BASE}/customers/${rand(Math.floor(CUSTOMERS / 4))}/orders?limit=10`, {
      timeout: TIMEOUT,
      tags: { endpoint: 'customer_orders', name: 'GET /customers/{id}/orders' },
    });
    check(res, { 'history 200': (x) => x.status === 200 });
  } else {
    const items = [];
    const n = 1 + rand(4);
    for (let i = 0; i < n; i++) items.push({ sku: sku(), quantity: [1, 2, 5, 10, 25][rand(5) - 1] });
    const body = JSON.stringify({ customer_id: rand(CUSTOMERS), items, promo_codes: [`PROMO${String(rand(400)).padStart(3, '0')}`] });
    const res = http.post(`${BASE}/quotes`, body, {
      timeout: TIMEOUT,
      headers: { 'Content-Type': 'application/json' },
      tags: { endpoint: 'create_quote', name: 'POST /quotes' },
    });
    check(res, { 'quote 200': (x) => x.status === 200 });
  }
}
