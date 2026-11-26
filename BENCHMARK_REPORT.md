# Benchmark & Observability Report — Day 14

> Mọi con số dưới đây lấy từ file JSON trong [`reports/`](reports/), CSV trong [`benchmark-results/`](benchmark-results/) và Prometheus/Jaeger của stack đang chạy, không ước lượng.

**Họ tên:** Do Thanh Mai — 2A202603862
**Ngày chạy:** 2026-11-26 (giờ trong report là UTC)
**Môi trường:** Laptop Windows 11, Docker Desktop 29.7.2 (VM WSL2: 12 vCPU / 3.7 GB RAM).
Bước 1 (develop) chạy trong container `python:3.11-slim` (agent + `load_test.py` + `run_eval.py` cùng container, gọi qua `localhost`).
Bước 2 (production) chạy stack Docker Compose `-p k5-day14-observability`, mỗi agent giới hạn `0.5 CPU / 256 MB` như `docker-compose.yml`.

> **Vì sao Bước 1 chạy trong container Linux?** Lần đầu chạy bằng Python Windows, kết quả bị nhiễu bởi network stack của Windows: với `MOCK_SLOW_RATE=0` (mock không thể chậm quá ~250 ms) vẫn có p99 = 12.9 s, các outlier rơi đúng mốc ~1/3/7/13 s của TCP SYN retransmit. Số đó phản ánh máy chứ không phản ánh agent, nên tôi xoá và đo lại toàn bộ trong container Linux (tương đương WSL2 theo hướng dẫn K5).

---

## 1. SLO của agent

| SLI | SLO | Lý do chọn ngưỡng này |
|---|---|---|
| p95 latency `/ask` | < 500 ms | LLM mock mất ~160–250 ms/câu (p50 ≈ 204 ms). 500 ms ≈ 2× p50: đủ chỗ cho jitter + retrieval, nhưng bắt được ngay khi request phải xếp hàng hoặc tail latency lan lên p95. Khớp ngưỡng mặc định của `load_test.py`. |
| Error rate `/ask` | < 2 % | Upstream mock lỗi ngẫu nhiên 1 % (`MOCK_ERROR_RATE=0.01`) → baseline ~1 %. Ngưỡng 2 % cho phép dao động thống kê ở 300 request nhưng bắt được khi lỗi tăng gấp đôi. (Alert production dùng 5 % để tránh báo giả với lưu lượng thấp.) |
| Accuracy trên golden dataset | ≥ 85 % (CI gate); mục tiêu release 100 % | 85 % là ngưỡng job CI chặn merge. Trước khi release thật thì chạy gate `--min-accuracy 1.0 --baseline` để không có câu nào bị regression. |

---

## 2. Benchmark hiệu năng (develop, `load_test.py`)

### 2.1 Concurrency vs latency (agent v2, 300 request mỗi mức)

| Concurrency | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Error rate | SLO |
|---|---|---|---|---|---|---|
| 1 | 3.62 | 204.2 | 257.7 | 1739.6 | 2.33 % (6×503, 1 ReadTimeout) | ❌ FAIL (error) |
| 10 | 34.08 | 203.8 | 302.8 | 1722.3 | 1.00 % | ✅ PASS |
| 50 | 40.75 | 600.1 | 3950.6 | 5767.7 | 0.67 % | ❌ FAIL (p95) |
| 100 | 48.34 | 1023.3 | 4463.3 | 4739.6 | 0.33 % | ❌ FAIL (p95) |

File: `reports/load_v2_c1.json`, `load_v2_c10.json`, `load_v2_c50.json`, `load_v2_c100.json`.

**Nhận xét:** RPS tăng gần tuyến tính từ c=1 → c=10 (3.6 → 34.1, ~9.4×) vì mỗi request chủ yếu là *chờ* LLM (`asyncio.sleep`), nên event loop xử lý song song được nhiều request mà p50 gần như không đổi (~204 ms). Sau c=10 RPS gần như phẳng (40.8 rồi 48.3) trong khi p50 tăng 3–5× và p95 vượt 4 s: agent chạy **1 process uvicorn, 1 event loop**, và phần CPU của mỗi request (parse JSON, pydantic, Prometheus, ghi log JSON) cộng lại thành trần ~40–50 RPS. Vượt trần thì request phải xếp hàng. Định luật Little khớp số đo: c=100 / 48.3 RPS ≈ 2.1 s thời gian trong hệ thống, gần avg đo được 1.51 s. Muốn tăng thêm thì phải scale ngang (nhiều process/instance), không tăng concurrency.

c=1 fail SLO chỉ vì error rate (latency vẫn đạt, p95 = 258 ms): 6 lỗi 503 từ upstream mock (`MOCK_ERROR_RATE=0.01`, kỳ vọng ~3/300) cộng 1 `ReadTimeout` (request vượt timeout 10 s của client), tổng 7/300 = 2.33 %, vừa qua ngưỡng 2 %. Đây là ví dụ cho thấy với cỡ mẫu nhỏ thì SLO error rate cần cửa sổ dài hơn 300 request.

### 2.2 Tail latency (`--requests 300 --concurrency 20`)

| `MOCK_SLOW_RATE` | avg (ms) | p95 (ms) | p99 (ms) |
|---|---|---|---|
| 0 | 213.1 | 314.8 | 382.8 |
| 0.03 (mặc định) | 256.1 | 332.7 | 1698.0 |
| 0.1 | 404.4 | 1706.6 | 1781.4 |

File: `reports/load_v2_slow_0.json`, `load_v2_slow_0.03.json`, `load_v2_slow_0.1.json`.

**Nhận xét:** Chỉ số nhạy nhất là **p99** (rồi tới p95). Từ 0 → 0.03, avg chỉ tăng 43 ms (+20 %) nhưng p99 tăng từ 383 ms lên 1698 ms (×4.4): 3 % request chậm thêm 1.5 s rơi đúng vào top 1 %. Lên 0.1 thì nhóm chậm (10 %) vượt quá 5 %, nên cả **p95** nhảy lên 1707 ms trong khi avg mới 404 ms, trông vẫn "ổn". Average trộn 90 % request nhanh với 10 % request rất chậm thành một con số không đại diện cho user nào, nên che mất việc cứ 10 user lại có 1 người chờ gần 2 giây. SLO phải đặt theo percentile (p95/p99) vì nó trả lời "X % user được phục vụ nhanh hơn ngưỡng", tức đúng trải nghiệm người dùng.

---

## 3. Benchmark chất lượng (develop, `eval/run_eval.py`, 23 câu golden)

| Chỉ số | Agent v1 | Agent v2 | Agent v2 (sau khi sửa KB) |
|---|---|---|---|
| Accuracy | 4.35 % (1/23) | 91.3 % (21/23) | 100 % (23/23) |
| Avg tokens / câu | 57.5 | 108.7 | 116.8 |
| Tổng cost (USD) | 0.000409 | 0.000756 | 0.000818 |
| Cost / câu đúng (USD) | 0.00040935 | 0.00003599 | 0.00003556 |
| Latency p50 / p95 (ms) | 168.2 / 200.6 | 200.6 / 239.0 | 203.9 / 352.5 |
| Quality gate | FAIL (≥ 80 %) | PASS (≥ 80 %, 0 regression vs v1) | PASS (≥ 100 %, 0 regression vs v2) |

File: `reports/eval_v1.json`, `reports/eval_v2.json`, `reports/eval_v2_fixed.json`.

**Những câu v2 trả lời sai ban đầu và cách bạn sửa:**

| ID | Keyword bị thiếu | Bạn đã sửa gì |
|---|---|---|
| security-02 ("JWT khác gì API key trong xác thực?") | `token`, `hết hạn`, `chữ ký` | KB không có tài liệu nào khớp "jwt" nên v2 rơi về câu trả lời generic. Thêm entry trigger `["jwt", "json web token"]` giải thích JWT là token có **chữ ký** số, chứa thời điểm **hết hạn** (`exp`), so với API key cố định. |
| scaling-03 ("Kubernetes HPA scale dựa trên những chỉ số nào?") | `cpu`, `memory`, `custom metrics` | Không có tài liệu về HPA. Thêm entry trigger `["hpa", "horizontal pod autoscaler", "autoscal"]` nêu HPA scale theo **CPU**, **memory** hoặc **custom metrics**. |

Trước khi thêm, tôi grep `golden_dataset.jsonl` để chắc các trigger mới (`jwt`, `hpa`, `autoscal`) không xuất hiện ở câu hỏi nào khác. Retrieval lấy top-1 theo số keyword khớp, nên trigger trùng có thể "cướp" câu khác và gây regression. Kết quả: `--baseline reports/eval_v2.json` báo **2 câu cải thiện, 0 regression**. `golden_dataset.jsonl` không bị sửa. File đã sửa: `develop/utils/mock_llm.py`, chép sang `production/utils/mock_llm.py`.

**Quality gate trong CI:** [`.github/workflows/eval.yml`](.github/workflows/eval.yml) chạy agent v2 rồi `python eval/run_eval.py --min-accuracy 0.85`. `run_eval.py` trả **exit code 1** khi accuracy < ngưỡng hoặc có regression so với `--baseline`, step đó fail làm job fail, và branch protection (required check `quality-gate`) không cho merge PR.

**Nhận xét về trade-off chất lượng / chi phí / latency giữa v1 và v2:** v2 thêm bước retrieval nên prompt dài hơn: tokens/câu ×1.9 (57.5 → 108.7), tổng cost ×1.85, p50 latency +32 ms (retrieval ~20 ms + xử lý prompt dài). Đổi lại accuracy tăng từ 4 % lên 91 %. Chỉ số đúng để so là **cost / câu đúng**: v1 tốn $0.000409 cho 1 câu đúng, v2 chỉ $0.000036, **rẻ hơn ~11×**, vì v1 "rẻ" nhưng gần như toàn trả lời sai. Sau khi sửa KB, cost/câu đúng còn giảm nhẹ ($0.00003556) vì thêm 2 câu đúng chỉ tốn thêm 8 token trung bình. p95 của lần eval cuối (352 ms) cao hơn do một request trúng tail latency ngẫu nhiên (`MOCK_SLOW_RATE` mặc định 0.03), không phải do KB.

---

## 4. Observability stack (production)

Stack: `docker compose -p k5-day14-observability up -d --build` (agent ×2 + Nginx + Prometheus + Grafana + Jaeger + Locust). Ghi chú sửa lỗi: image agent ban đầu crash `No module named 'uvicorn'` vì user `agent` có HOME `/app` nên Python tìm user site ở `/app/.local`. Tôi thêm `ENV PYTHONUSERBASE=/home/agent/.local` vào `production/Dockerfile`. `promtool test rules alert_rules_test.yml` → `SUCCESS`.

**Tải nền cho bài tập:** Locust headless 10 user (`-u 10 -r 2`). Ban đầu tôi chạy 30 user như hướng dẫn, nhưng trên máy này 2 agent (mỗi cái 0.5 CPU) đã quá tải ngay ở baseline (`docker stats`: agent 42–55 % CPU, chạm giới hạn; p95 /ask = 5 s; `AgentHighLatencyP95` tự firing lúc 15:01:35 khi chưa đổi gì). Thí nghiệm trên một hệ thống đã đỏ sẵn thì không đo được gì, nên tôi hạ xuống 10 user để baseline sạch.

### Exercise 7.4 — đọc dashboard (Prometheus, cùng PromQL với panel Grafana)

| Thời điểm | Tải | p95 /ask | avg /ask | Req/s theo instance | Error rate | Tokens/s input / output | Cost |
|---|---|---|---|---|---|---|---|
| 15:01:33 | 30 user | 5.0 s (chạm bucket trên) | 1.83 s | 3.05 / 4.04 | 1.14 % | 527 / 280.5 | $0.60/h |
| 15:15:47 | 10 user | 0.381 s | 0.398 s | 2.04 / 2.06 | 1.02 % | 281.4 / 149.6 | $0.42/h |

1. **p95 và avg:** ở 10 user p95 ≈ avg ≈ 0.38–0.40 s; ở 30 user p95 = 5 s trong khi avg 1.83 s. Khoảng cách lớn cho thấy phân phối có **đuôi dài**: phần lớn request vẫn nhanh nhưng một nhóm phải xếp hàng rất lâu, và average che mất nhóm đó.
2. **Nginx có chia đều không:** gần đều (2.04 vs 2.06 req/s ở 10 user). Nginx round-robin, và `resolve` + Docker DNS nên tự thấy instance mới. Ở 30 user lệch hơn (3.05 vs 4.04) vì instance chậm bị `proxy_next_upstream` và passive health check (`max_fails`) bỏ qua tạm thời.
3. **Vì sao input tokens/s > output tokens/s (281 vs 150):** prompt gửi LLM = system prompt + **tài liệu retrieve được (RAG context)** + câu hỏi, dài hơn nhiều so với câu trả lời ngắn. v2 càng thêm context thì input càng tăng (đổi sang v1 ở thí nghiệm E, input tokens/s giảm còn 223).
4. **`curl http://localhost:8080/metrics`** trả **404** của Nginx: `nginx.conf` có `location = /metrics { return 404; }`. `/metrics` lộ thông tin nội bộ (route, lưu lượng, version, cost), nên chỉ Prometheus scrape trực tiếp qua mạng nội bộ Docker (`agent:8000/metrics`), không public qua cổng vào.

### 4.1 Screenshot

- [x] [`screenshots/grafana-dashboard.png`](screenshots/grafana-dashboard.png): dashboard **Day 14 — AI Agent Overview** khi đang có tải. Chụp lúc chạy thí nghiệm A+B nên Error rate **20.89 %** và Latency p95 **1.93 s** đỏ; traffic 1.0 req/s, 2 instance. Phần dưới dashboard (LLM latency, tokens/s, cost, req/s theo instance): [`grafana-dashboard-2.png`](screenshots/grafana-dashboard-2.png)
- [x] [`screenshots/jaeger-slow-trace.png`](screenshots/jaeger-slow-trace.png): trace `a06319c8…`, 1.7 s, span `chat mock-llm-small` chiếm 98.4 % (chi tiết ở 4.3)
- [x] [`screenshots/jaeger-error-trace.png`](screenshots/jaeger-error-trace.png): trace `07df15f1…`, chế độ *Trace Logs*, event `exception` (`LLMError: 503`) ở `chat mock-llm-small` và `agent.run`
- [x] [`screenshots/prometheus-alert-firing.png`](screenshots/prometheus-alert-firing.png): nhóm `agent-slo` **FIRING (2)**: `AgentHighErrorRate` (giá trị 0.199) và `AgentHighLatencyP95` (1.895 s) cùng firing

### 4.2 Thí nghiệm "phá hệ thống" (Locust 10 user chạy liên tục; thời gian đo bằng script poll `/api/v1/alerts` mỗi 3 s)

| # | Thay đổi | Alert nào firing | Thời gian từ lúc đổi → firing | Panel nào phản ánh rõ nhất |
|---|---|---|---|---|
| A | `MOCK_ERROR_RATE=0.2` (đổi 15:22:25, chạy cùng B) | `AgentHighErrorRate` (giá trị 20.3 %) | **2 phút 11 s** (firing 15:24:36; pending từ 15:23:32) | Error rate /ask (21.5 %), trace lỗi trong Jaeger |
| B | `MOCK_SLOW_RATE=0.3` (cùng lúc A) | `AgentHighLatencyP95` (p95 = 1.89 s) | **3 phút 11 s** (firing 15:25:36) | Latency p50/p95/p99; LLM latency p95 1.91 s |
| C | `LLM_MODEL=mock-llm-large` (đổi 15:27:33) | `LLMCostBurnRateHigh` (giá trị $6.37/h) | **3 phút 58 s** (firing 15:31:31; pending từ 15:29:27) | Cost USD/giờ: $6.76/h so với baseline $0.42/h (~16×) |
| D | `docker pause k5-day14-observability-agent-1` (15:36:14) | `AgentInstanceDown` (instance 172.23.0.8) | **45 s** (firing 15:36:59) | Instances up = 1; req/s instance kia tăng lên 3.68 |
| E | `AGENT_VERSION=v1` (đổi 15:37:16, quan sát 4 phút) | **Không có** | — | Tokens/s giảm (input 317 → 223), p95 còn giảm (0.24 s). Mọi panel hạ tầng xanh |

Ghi chú thời gian: thời gian "đổi → firing" gồm ~20–40 s Compose tạo lại container, cửa sổ `rate(...[1m])` (hoặc `[5m]` cho cost) cần đủ dữ liệu mới, cộng điều kiện `for:` (1 m cho error rate, 2 m cho latency/cost, 30 s cho instance down). Vì vậy D (không cần rate window) nhanh nhất, C (rate 5 m + for 2 m) chậm nhất. Ảnh `prometheus-alert-firing.png` chụp lúc A+B cùng firing.

Phân tích D: lúc pause, `up == 0` nên alert bắn, nhưng **error rate của agent gần như không đổi (0.63 %)**. Request bị kẹt ở instance pause chờ tới `proxy_read_timeout` rồi Nginx trả 504 hoặc chuyển sang instance khác. Agent không bao giờ xử lý xong request đó nên metric của agent không đếm. Metric chỉ thấy những gì *chính service đó* thấy, nên production cần thêm giám sát ở tầng LB và synthetic check từ ngoài. Dùng `pause` thay vì `stop` vì container stop biến mất khỏi DNS, Prometheus coi target không tồn tại chứ không phải "down".

**Thí nghiệm E không làm alert nào firing. Bạn sẽ phát hiện loại sự cố này trong production bằng cách nào?**

Đây là lỗi **chất lượng**, không phải lỗi hạ tầng. v1 vẫn trả 200, nhanh hơn, rẻ hơn, nên mọi Golden Signal đều "khoẻ" trong khi accuracy rơi từ 91 % xuống 4 % (Bước 1). Cách bắt:
1. **Trước deploy:** quality gate trong CI (`run_eval.py --min-accuracy 0.85 --baseline ...`, exit code 1 chặn merge/deploy). Đây là chốt chặn chính.
2. **Sau deploy, canary + eval:** chạy golden dataset định kỳ (synthetic) vào production và alert khi accuracy giảm.
3. **Proxy metric chất lượng trên traffic thật:** retrieval hit ratio (`agent_retrieval_total`), tỉ lệ câu trả lời generic/fallback, độ dài câu trả lời, tokens/câu thay đổi đột ngột, `agent_info{version=...}` đổi. Đặt alert khi lệch khỏi baseline.
4. **Tín hiệu người dùng và LLM-as-judge** trên mẫu traffic (👍/👎, tỉ lệ hỏi lại).

### 4.3 Debug bằng trace

Trace trong ảnh [`screenshots/jaeger-slow-trace.png`](screenshots/jaeger-slow-trace.png). Chụp lúc đang chạy thí nghiệm A+B (`MOCK_SLOW_RATE=0.3`), Locust 10 user, instance `52a3efd10473`:

- `trace_id`: `a06319c8253be38a422d1efa0e88773e`
- Tổng thời gian: **1717.5 ms** (span gốc `POST /ask`, status 200)
- Span chiếm nhiều thời gian nhất: **`chat mock-llm-small` 1690.3 ms (98.4 %)**; `agent.run` 1711.3 ms (99.6 %), `agent.retrieve_context` 20.4 ms (1.2 %)
- Dòng log tương ứng (`docker compose -p k5-day14-observability logs agent | grep a06319c8...`):

```json
{"ts": "2026-11-26T18:20:58.640496+00:00", "level": "INFO", "service": "observable-agent", "instance": "52a3efd10473", "event": "llm_call", "trace_id": "a06319c8253be38a422d1efa0e88773e", "span_id": "855758e07b36b6df", "request_id": "6be96f421efd", "model": "mock-llm-small", "agent_version": "v2", "input_tokens": 83, "output_tokens": 44, "cost_usd": 3.9e-05, "llm_ms": 1690.0}
{"ts": "2026-11-26T18:20:58.642384+00:00", "level": "INFO", "service": "observable-agent", "instance": "52a3efd10473", "event": "http_request", "trace_id": "a06319c8253be38a422d1efa0e88773e", "span_id": "855758e07b36b6df", "request_id": "6be96f421efd", "method": "POST", "route": "/ask", "status": 200, "ms": 1714.2}
```

**Kết luận:** chậm do **LLM**. Request trúng tail latency của mock (+1.5 s, `MOCK_SLOW_RATE`): log ghi `llm_ms: 1690.0`, khớp đúng span `chat` 1690.3 ms, còn retrieval chỉ 20 ms. Giờ trong Jaeger là giờ máy (UTC+7: 01:20:56), log ghi UTC (18:20:58).

**Phát hiện thêm, khi trace không trùng với log** (stack baseline, instance `02483646c86c`):

- `trace_id`: `dd2915a3f73c8216da9d963cf40ceb6d`
- Tổng thời gian: **6502.1 ms**
- Span chiếm nhiều thời gian nhất: **`chat mock-llm-small` 6468.2 ms (99.5 %)**; `agent.retrieve_context` 19.5 ms
- Dòng log tương ứng:

```json
{"ts": "2026-11-26T15:44:21.894739+00:00", "level": "INFO", "service": "observable-agent", "instance": "02483646c86c", "event": "llm_call", "trace_id": "dd2915a3f73c8216da9d963cf40ceb6d", "span_id": "6c0b2d328056ab8d", "request_id": "c2e2167180f4", "model": "mock-llm-small", "agent_version": "v2", "input_tokens": 73, "output_tokens": 35, "cost_usd": 3.2e-05, "llm_ms": 1645.9}
{"ts": "2026-11-26T15:44:21.898073+00:00", "level": "INFO", "service": "observable-agent", "instance": "02483646c86c", "event": "http_request", "trace_id": "dd2915a3f73c8216da9d963cf40ceb6d", "span_id": "6c0b2d328056ab8d", "request_id": "c2e2167180f4", "method": "POST", "route": "/ask", "status": 200, "ms": 6495.4}
```

**Đọc trace + log cùng nhau:** span LLM chiếm 99.5 %, đúng kiểu "LLM là phần chậm nhất". Nhưng log ghi `llm_ms: 1645.9`: mock chỉ *định* ngủ 1.65 s (một request trúng tail +1.5 s của `MOCK_SLOW_RATE`), còn thực tế span kéo dài 6.47 s. ~4.8 s chênh lệch là thời gian `asyncio.sleep` không được đánh thức đúng hạn, tức **event loop của instance này bị đói CPU**. Cùng giây đó, trace `8f59c41423fa469200a12d38fc41d7ad` trên cùng instance có span gốc 6650.6 ms trong khi `agent.run` chỉ 235.9 ms (log `ms: 357.1`): 6.3 s mất *ngoài* code agent. Hai trace cùng chỉ về một sự cố CPU throttling (giới hạn 0.5 CPU) khớp với `docker stats`, chứ không phải LLM chậm. Không có `trace_id` để nối log ↔ trace thì rất dễ kết luận sai là "LLM chậm".

**Trace lỗi trong ảnh** [`screenshots/jaeger-error-trace.png`](screenshots/jaeger-error-trace.png) (thí nghiệm A+B, chế độ *Trace Logs*):

- `trace_id`: `07df15f14f06c0ee15443189ecccf006`, tổng **873.9 ms**, `POST /ask` trả **503**.
- `chat mock-llm-small` 847.1 ms và `agent.run` 871.0 ms đều có status ERROR và event **`exception`**: `exception.type = utils.mock_llm.LLMError`, `exception.message = Upstream LLM error: 503 Service Unavailable (mock)`. `agent.retrieve_context` 23.5 ms không lỗi.
- Log tương ứng:

```json
{"ts": "2026-11-26T18:23:44.176876+00:00", "level": "INFO", "service": "observable-agent", "instance": "4d19ab4a9f38", "event": "llm_error", "trace_id": "07df15f14f06c0ee15443189ecccf006", "span_id": "f0f609a95caa3042", "request_id": "a999ee471e79", "error": "Upstream LLM error: 503 Service Unavailable (mock)"}
{"ts": "2026-11-26T18:23:44.177126+00:00", "level": "INFO", "service": "observable-agent", "instance": "4d19ab4a9f38", "event": "http_request", "trace_id": "07df15f14f06c0ee15443189ecccf006", "span_id": "f0f609a95caa3042", "request_id": "a999ee471e79", "method": "POST", "route": "/ask", "status": 503, "ms": 873.3}
```

Trace này vừa lỗi vừa chậm: request trúng tail (+1.5 s), và mock lỗi ở nửa thời gian latency ((~200 + 1500) / 2 ≈ 850 ms). Nghĩa là user vừa chờ gần 0.9 s vừa nhận 503, là kiểu lỗi tệ nhất. Retry phía client phải có timeout/backoff hợp lý.

Một trace lỗi khác ở thí nghiệm A: `c645ba7dff7fc779c9d527399ea0f61c`, tổng 130.1 ms (lỗi không trúng tail nên trả về nhanh). `chat mock-llm-small` 90.7 ms có `error=true`, `otel.status_description = "LLMError: Upstream LLM error: 503 Service Unavailable (mock)"` và event **`exception`** (`utils.mock_llm.LLMError`); lỗi lan lên `agent.run` và `POST /ask` (status ERROR). Log tương ứng:

```json
{"ts": "2026-11-26T15:23:25.801701+00:00", "level": "INFO", "service": "observable-agent", "instance": "03c8073d9162", "event": "llm_error", "trace_id": "c645ba7dff7fc779c9d527399ea0f61c", "span_id": "574eb9d7e4edc2a3", "request_id": "dcd587c07d99", "error": "Upstream LLM error: 503 Service Unavailable (mock)"}
```

Lỗi trả về nhanh (130 ms so với ~200 ms thành công) vì mock lỗi ở nửa thời gian latency, giống provider thật trả 503 sớm.

---

## 5. Benchmark scaling (production, Locust headless, 100 users, ramp 10/s, 2 phút)

| Số instance | RPS | p50 (ms) | p95 (ms) | p99 (ms) | Failures |
|---|---|---|---|---|---|
| 1 | 11.45 | 8200 | 11000 | 21000 | 551 / 1284 (42.9 %): 545×504, 4×503, 2 broken connection |
| 3 | 24.50 | 270 | 10000 | 14000 | 1583 / 2815 (56.2 %): 1285×502, 289×504, 9×503 |

Dòng `Aggregated` trong `benchmark-results/scale_1_stats.csv` và `scale_3_stats.csv`; chi tiết lỗi trong `scale_*_failures.csv`. Riêng `POST /ask`: 1 instance 10.42 RPS (617 thành công), 3 instance 22.29 RPS (1096 thành công).

> Lưu ý phương pháp: lệnh `docker compose run locust` (không có `--no-deps`) tự khởi động lại service phụ thuộc và kéo `agent` về `replicas: 2` mặc định. Lần chạy `scale_1` đầu tiên của tôi vì thế thực ra có 2 instance (agent-2 được tạo đúng lúc Locust bắt đầu), nên tôi bỏ kết quả đó và chạy lại cả hai lần với `--no-deps`.

**Giải thích kết quả:** Scale 1 → 3 **cải thiện mạnh p50** (8.2 s → 0.27 s) và **gấp đôi RPS** (11.5 → 24.5; `/ask` thành công từ ~5.1/s lên ~9.1/s), nhưng **p95 không đổi (~10 s)** và tỉ lệ lỗi vẫn rất cao. Cả hai lần hệ thống đều quá tải: 100 user nghỉ 0.5–2 s cần ~60–80 RPS, gấp nhiều lần khả năng.

- **Nút thắt là CPU của từng instance, không phải LLM.** Trong lần chạy scale_3, Prometheus cho thấy LLM p95 chỉ **0.198 s** trong khi HTTP `/ask` p95 ≥ 5 s (chạm bucket cao nhất). Ngay sau đó, `docker stats` với tải 30 user cho thấy mỗi agent ở **42–55 % CPU, tức đúng giới hạn `cpus: "0.5"`** (bị cgroup throttle), dù chỉ phục vụ 3–4 req/s. Thời gian còn lại là request chờ CPU trong event loop, không phải chờ LLM. Trace ở mục 4.3 cho thấy đúng hiện tượng này: span LLM định ngủ 1.65 s nhưng thực tế mất 6.47 s.
- **p95 = 10 s là con số của Nginx**, không phải của agent: request chờ quá `proxy_read_timeout 10s` thì Nginx trả **504**. Sau 504 Nginx đánh dấu upstream "failed" trong `fail_timeout` (mặc định 10 s, `max_fails=1`), và khi mọi upstream đều bị đánh dấu thì trả ngay **502 "no live upstreams"** (log Nginx). Với 3 instance, RPS cao hơn nên tạo ra nhiều 502 "rẻ" hơn, đó là lý do tỉ lệ lỗi của scale_3 cao hơn dù agent phục vụ được nhiều câu đúng hơn.
- Muốn p95 thật sự giảm: tăng CPU mỗi instance hoặc tăng số instance cho tới khi capacity > tải, autoscale theo `agent_in_flight_requests`/CPU, và nới `max_fails`/`fail_timeout` để một lần timeout không loại cả instance.

---

## 6. Kết luận

- 3 điều tôi học được về benchmark & observability:
  1. **Average nói dối, percentile thì không:** với 10 % request chậm, avg chỉ 404 ms nhưng p95 = 1.7 s. SLO và alert phải dựa trên p95/p99.
  2. **Benchmark phải kiểm soát môi trường và đọc kỹ công cụ:** số đo trên Windows bị nhiễu bởi TCP retransmit; `docker compose run` âm thầm đổi số instance; p95 = 10 s hoá ra là timeout của Nginx. Nếu không đối chiếu nhiều nguồn (Locust, Prometheus, `docker stats`, log Nginx) thì rất dễ kết luận sai nút thắt.
  3. **Metric hạ tầng không bắt được lỗi chất lượng:** đổi sang v1 làm accuracy rơi từ 91 % xuống 4 % mà không alert nào kêu. Cần eval/quality gate trong CI và giám sát chất lượng ở production.
- Nếu đưa agent này lên production thật, tôi sẽ thêm: (1) alert **error rate/latency ở tầng Nginx/LB** và synthetic check từ bên ngoài (bắt được 502/504 mà agent không thấy); (2) alert **CPU throttling / saturation** (`agent_in_flight_requests`, `container_cpu_cfs_throttled_seconds_total`) để cảnh báo trước khi latency vỡ; (3) **online quality signal**: retrieval hit ratio thấp, tỉ lệ câu trả lời generic, feedback 👍/👎, và LLM-as-judge trên mẫu traffic thật; (4) **error budget burn-rate alert** nhiều cửa sổ (1 h/6 h) thay cho ngưỡng tĩnh; (5) alert cost theo ngày/tháng gắn với `DAILY_BUDGET_USD`.
