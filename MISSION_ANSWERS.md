# Day 14 Lab — Mission Answers

> Mọi output dưới đây là output thật từ lệnh tôi chạy (đã cắt bớt header `date`/`server`, che token).
> Máy làm bài: Windows 11 + Docker Desktop 29.7.2. Cổng `8000` trên máy đang bị một project khác chiếm, nên một số bài chạy ở cổng khác (ghi rõ ở từng chỗ) và gọi `127.0.0.1` thay vì `localhost`.

---

## Part 1: Localhost vs Production

### Exercise 1.1: Anti-patterns found (`01-localhost-vs-production/develop/app.py`)

1. **Hardcode secret** (dòng 17–18): `OPENAI_API_KEY = "sk-hardcoded-fake-key-never-do-this"` và `DATABASE_URL = "postgresql://admin:password123@..."`. Push lên GitHub là lộ key và mật khẩu DB, kể cả khi xoá sau đó (vẫn nằm trong lịch sử git).
2. **Log ra secret** (dòng 34): `print(f"[DEBUG] Using key: {OPENAI_API_KEY}")`. Tôi chạy thử và stdout in nguyên key: `[DEBUG] Using key: sk-hardcoded-fake-key-never-do-this`. Log thường được gửi lên hệ thống log tập trung, ai đọc log cũng thấy key.
3. **Dùng `print()` thay vì logging có cấu trúc** (dòng 33–38): không có level, timestamp, request id, không parse/lọc được, và in cả nội dung câu hỏi/câu trả lời (dữ liệu người dùng).
4. **Config cứng trong code** (dòng 21–22): `DEBUG = True`, `MAX_TOKENS = 500`. Muốn đổi giữa dev/staging/prod phải sửa code và build lại.
5. **Không có health check** (dòng 42): `GET /health` trả **404** (đã thử). Platform không biết app còn sống để restart, load balancer không biết để ngừng route.
6. **Bind `host="localhost"`** (dòng 51): trong container, app chỉ nghe trên loopback của container nên từ ngoài không gọi được. Production phải bind `0.0.0.0`.
7. **Port cố định 8000** (dòng 52): Railway/Render cấp port qua biến `PORT`. Port cứng thì health check của platform fail.
8. **`reload=True` khi chạy thật** (dòng 53): file watcher tốn CPU, tự restart khi file đổi, không dành cho production.
9. **Không xử lý graceful shutdown**: không có lifespan / SIGTERM handler, không đóng kết nối, request đang chạy có thể bị cắt.
10. **Không validate input**: `question: str` nhận qua query string, không giới hạn độ dài.

### Exercise 1.2: Chạy basic version

```text
$ curl -i -X POST "http://127.0.0.1:8000/ask?question=Hello"
HTTP/1.1 200 OK
content-type: application/json

{"answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé."}

$ curl -X POST http://127.0.0.1:8000/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
{"detail":[{"type":"missing","loc":["query","question"],"msg":"Field required","input":null}]}   ← 422: bản develop chỉ nhận query param

$ curl http://127.0.0.1:8000/health
{"detail":"Not Found"}   ← 404

--- stdout của server:
[DEBUG] Got question: Hello
[DEBUG] Using key: sk-hardcoded-fake-key-never-do-this
[DEBUG] Response: Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé.
```

**Quan sát:** nó chạy, nhưng chưa production-ready: lộ secret ra log, không có health check, chỉ nghe trên localhost.

Bản production (`PORT=8011 ENVIRONMENT=staging python app.py`):

```text
$ curl http://127.0.0.1:8011/health
{"status":"ok","uptime_seconds":2.3,"version":"1.0.0","environment":"staging","timestamp":"2026-11-26T14:30:42.062105+00:00"}
$ curl http://127.0.0.1:8011/ready
{"ready":true}
$ curl -X POST http://127.0.0.1:8011/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
{"question":"Hello","answer":"Đây là câu trả lời từ AI agent (mock). ...","model":"gpt-4o-mini"}
--- log: WARNING:root:OPENAI_API_KEY not set — using mock LLM   ← không in giá trị key
         INFO: Uvicorn running on http://0.0.0.0:8011           ← bind 0.0.0.0, port từ env
```

### Exercise 1.3: Comparison table

| Feature | Develop | Production | Tại sao quan trọng? |
|---------|---------|------------|---------------------|
| Config | Hardcode trong code (`DEBUG = True`, key, DB URL) | `config.py` đọc env (`os.getenv`), có `validate()` fail-fast khi thiếu `AGENT_API_KEY` ở production | Cùng một image chạy được ở dev/staging/prod chỉ bằng đổi env; secret không bao giờ vào git. |
| Secrets | `sk-...` và `password123` nằm trong code, còn bị `print` ra log | Đọc từ env, log chỉ ghi "not set", không ghi giá trị | Lộ key là mất tiền/dữ liệu; key trong lịch sử git phải revoke chứ xoá file không đủ. |
| Health check | Không có (`/health` → 404) | `/health` (liveness) + `/ready` (readiness, 503 khi chưa sẵn sàng) | Platform dùng liveness để restart container treo, LB dùng readiness để ngừng gửi traffic vào instance chưa sẵn sàng. |
| Logging | `print()` text tự do, in cả secret | Log JSON (`{"event": "agent_request", "question_length": ...}`), không log secret/nội dung | JSON parse được ở Loki/Datadog/CloudWatch: lọc theo field, đếm lỗi, nối với trace. |
| Host / Port | `localhost:8000` cố định | `0.0.0.0` + `PORT` từ env | Container và cloud cần nghe trên mọi interface và đúng port platform cấp. |
| Reload / Debug | `reload=True` luôn bật | Chỉ reload khi `DEBUG=true` | Reload ở production tốn tài nguyên, có thể restart giữa chừng. |
| Shutdown | Đột ngột | Graceful: lifespan đánh dấu `is_ready=False`, chờ request in-flight rồi thoát; có handler SIGTERM | Deploy/scale-in gửi SIGTERM. Tắt đột ngột làm user nhận lỗi và có thể mất dữ liệu đang ghi. |
| CORS | Không cấu hình | `allowed_origins` từ env | Chỉ cho phép frontend hợp lệ gọi API từ browser. |

---

## Part 2: Docker

### Exercise 2.1: Dockerfile questions (`02-docker/develop/Dockerfile`)

1. **Base image:** `python:3.11`, bản Debian đầy đủ (có compiler, header, nhiều tool), nên image to.
2. **Working directory:** `/app` (`WORKDIR /app`); mọi `COPY`/`CMD` sau đó tính từ đây.
3. **Vì sao COPY `requirements.txt` trước:** Docker cache theo layer. Copy riêng `requirements.txt` rồi `pip install` thì layer cài thư viện chỉ build lại khi `requirements.txt` đổi. Sửa code (`COPY app.py` ở sau) chỉ làm build lại layer nhẹ cuối cùng, không phải cài lại toàn bộ dependencies. Nếu `COPY . .` trước thì đổi 1 dòng code cũng làm mất cache của bước `pip install`.
4. **CMD vs ENTRYPOINT:** `CMD` là lệnh/tham số **mặc định**, bị thay khi chạy `docker run image <lệnh khác>`. `ENTRYPOINT` là executable **cố định** của container; tham số của `docker run` (hoặc `CMD`) được nối vào sau nó, và chỉ đổi được bằng `--entrypoint`. Hay dùng `ENTRYPOINT ["uvicorn"]` + `CMD ["app:app", "--port", "8000"]`. Dạng exec (`["..."]`) làm process là PID 1 nên nhận được SIGTERM.

### Exercise 2.2: Build và run

```text
$ docker build -f 02-docker/develop/Dockerfile -t my-agent:develop .
$ docker run -d -p 127.0.0.1:8020:8000 my-agent:develop      # cổng 8020 vì 8000 bận
$ curl -i -X POST "http://127.0.0.1:8020/ask?question=What%20is%20Docker%3F"
HTTP/1.1 200 OK
{"answer":"Container là cách đóng gói app để chạy ở mọi nơi. Build once, run anywhere!"}
$ curl http://127.0.0.1:8020/health
{"status":"ok","uptime_seconds":0.7,"container":true}
```

### Exercise 2.3: Multi-stage build & image size comparison

- **Stage 1 (`builder`, `python:3.11-slim`):** cài `gcc`, `libpq-dev` (build tools) rồi `pip install --user -r requirements.txt` vào `/root/.local`. Stage này chỉ để build, không deploy.
- **Stage 2 (`runtime`, `python:3.11-slim`):** tạo user non-root `appuser`, chỉ `COPY --from=builder /root/.local` (packages đã cài) + source code, có `HEALTHCHECK`, chạy uvicorn 2 worker.
- **Vì sao nhỏ hơn:** image cuối không chứa gcc, header, apt cache, pip cache và các layer trung gian của builder; base là `slim` thay vì bản full Debian (~1 GB).

```text
$ docker images my-agent
my-agent:advanced   240MB
my-agent:develop    1.67GB
$ docker image inspect my-agent:develop my-agent:advanced --format '{{index .RepoTags 0}} {{.Size}}'
my-agent:develop  426319419    (≈ 426.3 MB content size)
my-agent:advanced 57409397     (≈ 57.4 MB content size)
```

- Develop: **1.67 GB** (`docker images`) / 426.3 MB (content)
- Production: **240 MB** (`docker images`) / 57.4 MB (content)
- Difference: nhỏ hơn **85.6 %** theo `docker images` (1 − 240/1670), **86.5 %** theo content size (1 − 57.4/426.3)

(Docker 29 dùng containerd image store: `docker images` hiện dung lượng trên đĩa đã giải nén, `inspect .Size` là dung lượng nội dung. Tôi ghi cả hai để không lẫn.)

### Exercise 2.4: Docker Compose stack

Chạy `touch .env.local` rồi `docker compose -p k5-day14-docker up -d --build` trong `02-docker/production/`.

**Services được start (4):**

```text
agent    k5-day14-docker-agent   Up (health: starting)   8000/tcp                       ← không public
nginx    nginx:alpine            Up                      0.0.0.0:80->80, 0.0.0.0:443->443
qdrant   qdrant/qdrant:v1.9.0    Up (healthy)            6333-6334/tcp
redis    redis:7-alpine          Up (healthy)            6379/tcp
```

**Architecture diagram:**

```text
                 ┌──────────────────────── network "internal" (bridge) ────────────────────────┐
 Client ──:80──▶ │  Nginx (reverse proxy, LB,   ──▶  Agent (FastAPI, uvicorn ×2 workers) :8000  │
   (host)        │  rate limit 10r/s/IP,              │                    │                   │
                 │  security headers)                 ▼                    ▼                   │
                 │                              Redis :6379           Qdrant :6333             │
                 │                          (session, rate limit)   (vector DB cho RAG)        │
                 └──────────────────────────────────────────────────────────────────────────────┘
          volumes: redis_data, qdrant_data   ·   agent depends_on redis + qdrant (condition: service_healthy)
```

**Communicate thế nào:** tất cả chung network `internal`, gọi nhau bằng **tên service qua Docker DNS** (`redis://redis:6379/0`, `http://qdrant:6333`, Nginx `proxy_pass http://agent:8000`). Chỉ Nginx publish cổng ra host. Agent, Redis, Qdrant không lộ ra ngoài. Agent chỉ start khi Redis và Qdrant đã healthy (`depends_on.condition: service_healthy`).

```text
$ curl http://localhost/health
{"status":"ok","uptime_seconds":1.9,"version":"2.0.0","timestamp":"2026-11-26T15:50:40.598330"}

$ curl -i -X POST http://localhost/ask -H "Content-Type: application/json" -d '{"question": "Explain microservices"}'
HTTP/1.1 200 OK
Server: nginx                       ← đi qua Nginx
X-Frame-Options: DENY               ← security headers do Nginx thêm
X-Content-Type-Options: nosniff
X-XSS-Protection: 1; mode=block

{"answer":"Agent đang hoạt động tốt! (mock response) Hỏi thêm câu hỏi đi nhé."}
```

Dọn: `docker compose -p k5-day14-docker down`.

---

## Part 3: Cloud Deployment

### Exercise 3.1: Railway deployment (agent Part 6)

- URL: <https://agent-production-60a8ca8e.up.railway.app>. Xem [DEPLOYMENT.md](DEPLOYMENT.md) để chạy các lệnh kiểm tra.
- Cách làm: `cd 06-lab-complete && railway init && railway add --database redis && railway up . --path-as-root --service agent`, đặt `AGENT_API_KEY` (chuỗi ngẫu nhiên 32 byte), `REDIS_URL=${{Redis.REDIS_URL}}`, `ENVIRONMENT=production` bằng `railway variables`, rồi `railway domain`.
- Sự cố gặp khi deploy:
  - `AGENT_API_KEY` trên Railway ban đầu bị rỗng, nên mọi `/ask` có key vẫn 401 (agent fail-closed đúng thiết kế). Tôi đặt lại key ngẫu nhiên.
  - `railway up` không có `--path-as-root` upload cả repo và build nhầm `Dockerfile` Go ở gốc, nên build fail. Thêm `--path-as-root` thì chỉ upload `06-lab-complete/`.
- Kết quả 4 lệnh tự kiểm CP6: `200 / 200 / 401 / 200`. Rate limit trên cloud: 429 từ request thứ 11 trong phút. Chi tiết trong `DEPLOYMENT.md`; ảnh `screenshots/dashboard.png`, `running.png`, `test.png`.

### Exercise 3.2: So sánh `railway.toml` với `render.yaml`

| Khía cạnh | `railway.toml` (06-lab-complete) | `render.yaml` (06-lab-complete) | Vì sao khác |
|---|---|---|---|
| Phạm vi | Cấu hình **1 service** (build + deploy) | **Blueprint**: khai báo nhiều service (web agent + Key Value/Redis) và liên kết giữa chúng | Railway tạo Redis bằng UI/CLI (`railway add`) rồi tham chiếu biến; Render muốn cả hạ tầng là code. |
| Build | `builder = "DOCKERFILE"`, `dockerfilePath` | `runtime: docker`, `dockerfilePath`, **`rootDir: 06-lab-complete`** | Render đọc blueprint ở gốc repo nên phải chỉ thư mục con; Railway chạy `railway up` ngay trong thư mục. |
| Health check | `healthcheckPath = "/health"`, `healthcheckTimeout` | `healthCheckPath: /health` | Cùng ý: platform chỉ chuyển traffic sang bản mới khi `/health` 200 (zero-downtime deploy). |
| Restart | `restartPolicyType = "ON_FAILURE"`, `maxRetries = 3` | Render tự quản lý, không cần khai báo | Khác triết lý platform. |
| Secrets / env | Không chứa biến nào; đặt qua `railway variables` | `envVars` liệt kê biến; secret dùng `sync: false` (nhập tay trên dashboard) hoặc `generateValue: true`; `REDIS_URL` dùng `fromService` | Render cần khai báo biến trong file để blueprint tái tạo được, nhưng giá trị secret không được nằm trong git. |
| Port | Railway inject `PORT`; Dockerfile nghe `${PORT:-8000}` | Render inject `PORT` (mặc định 10000); cùng CMD đó | Vì thế CMD phải đọc `PORT` chứ không cố định 8000. |
| Plan / region | Chọn trên dashboard | `plan: free`, `region: singapore` ngay trong file | IaC đầy đủ hơn ở Render. |

Định dạng cũng khác: TOML (bảng `[build]`/`[deploy]`) so với YAML (danh sách `services:`).

### Exercise 3.3: GCP Cloud Run CI/CD (`03-cloud-deployment/production-cloud-run/`)

Pipeline `cloudbuild.yaml` chạy tự động khi push lên `main`, gồm 4 bước nối tiếp nhau bằng `waitFor`:
1. **test:** container `python:3.11-slim` cài `requirements.txt` + pytest rồi chạy `pytest tests/`; test fail thì pipeline dừng, không build.
2. **build:** `docker build` image, gắn 2 tag `gcr.io/$PROJECT_ID/ai-agent:$COMMIT_SHA` và `:latest`, dùng `--cache-from :latest` để tái dùng layer.
3. **push:** đẩy mọi tag lên Container Registry.
4. **deploy:** `gcloud run deploy` image theo đúng `$COMMIT_SHA` (truy vết và rollback được) lên region `asia-southeast1`, 1–10 instance, 512 Mi / 1 CPU, timeout 60 s, `OPENAI_API_KEY` lấy từ **Secret Manager** (`--set-secrets`), không nằm trong code.

`service.yaml` mô tả cùng service theo kiểu IaC (Knative): `minScale: 1` để tránh cold start, `maxScale: 10`, `containerConcurrency: 80`, secret `AGENT_API_KEY`/`OPENAI_API_KEY` qua `secretKeyRef`, `livenessProbe` gọi `/health`, `startupProbe` gọi `/ready`. Có thể apply bằng `gcloud run services replace service.yaml`.

---

## Part 4: API Security

### Exercise 4.1: API Key authentication (`04-api-gateway/develop`, chạy `AGENT_API_KEY=secret-key-123 PORT=8012 python app.py`)

- **Check ở đâu:** dependency `verify_api_key()` đọc header `X-API-Key` bằng `APIKeyHeader(name="X-API-Key", auto_error=False)`, được gắn vào `/ask` bằng `Depends(verify_api_key)`.
- **Sai key thì sao:** thiếu key → **401** "Missing API key"; key sai → **403** "Invalid API key" (bản mẫu). Ở Part 6 tôi trả **401 cho cả hai** theo hợp đồng, và so sánh bằng `hmac.compare_digest` để tránh timing attack.
- **Rotate key:** key đọc từ env `AGENT_API_KEY`, nên đổi biến môi trường trên platform rồi redeploy/restart là xong, không sửa code. Muốn rotate không downtime thì cho phép tạm 2 key (cũ + mới) trong thời gian chuyển, hoặc chuyển sang JWT/khoá có hạn.

```text
$ curl -i -X POST http://127.0.0.1:8012/ask -H "Content-Type: application/json" -d '{"question":"Hello"}'
HTTP/1.1 401 Unauthorized
{"detail":"Missing API key. Include header: X-API-Key: <your-key>"}

$ curl -i -X POST http://127.0.0.1:8012/ask -H "X-API-Key: wrong-key" -H "Content-Type: application/json" -d '{"question":"Hello"}'
HTTP/1.1 403 Forbidden
{"detail":"Invalid API key."}

$ curl -i -X POST http://127.0.0.1:8012/ask -H "X-API-Key: secret-key-123" -H "Content-Type: application/json" -d '{"question":"Hello"}'
HTTP/1.1 200 OK
{"question":"Hello","answer":"Tôi là AI agent được deploy lên cloud. Câu hỏi của bạn đã được nhận."}
```

### Exercise 4.2: JWT authentication (`04-api-gateway/production`, cổng 8013)

**JWT flow (`auth.py`):** `POST /auth/token` kiểm username/password → `create_token()` ký payload `{sub, role, iat, exp(+60 phút)}` bằng HS256 với `JWT_SECRET` → client gửi `Authorization: Bearer <token>` → `verify_token()` kiểm chữ ký + hạn, lấy `username`/`role` mà không cần tra DB. Hết hạn → 401 "Token expired", chữ ký sai → 403.

```text
$ curl -X POST http://127.0.0.1:8013/auth/token -H "Content-Type: application/json" -d '{"username":"student","password":"demo123"}'
{"access_token": "eyJhbGciOi...<masked>", "token_type": "bearer", "expires_in_minutes": 60}

$ curl -i -X POST http://127.0.0.1:8013/ask -H "Content-Type: application/json" -d '{"question":"Explain JWT"}'
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
{"detail":"Authentication required. Include: Authorization: Bearer <token>"}

$ curl -i -X POST http://127.0.0.1:8013/ask -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{"question":"Explain JWT"}'
HTTP/1.1 200 OK
{"question":"Explain JWT","answer":"Tôi là AI agent được deploy lên cloud. ...","usage":{"requests_remaining":9,"budget_remaining_usd":1.9e-05}}
```

### Exercise 4.3: Rate limiting

- **Algorithm:** **sliding window log**. Mỗi user có một `deque` timestamp; mỗi request xoá timestamp cũ hơn 60 s rồi đếm (`rate_limiter.py`).
- **Limit:** user thường **10 req/phút** (`rate_limiter_user`), admin 100 req/phút.
- **Bypass cho admin:** `app.py` chọn limiter theo role trong JWT: `rate_limiter_admin if role == "admin" else rate_limiter_user`. Đăng nhập `teacher` (role admin) được 100 req/phút. Muốn bỏ hẳn giới hạn thì bỏ qua `limiter.check()` khi role là admin.
- Hạn chế của bản mẫu: state nằm trong memory process, nên nhiều instance/worker thì mỗi cái đếm riêng và restart là mất. Part 6 tôi chuyển sang Redis sorted set.

Vòng lặp 20 request với cùng token (request 1 là lệnh ở 4.2):

```text
Request 2 -> HTTP 200
...
Request 10 -> HTTP 200
Request 11 -> HTTP 429
...
Request 20 -> HTTP 429

$ curl -i ... (request 21)
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10
x-ratelimit-remaining: 0
x-ratelimit-reset: 1795703885
retry-after: 45
{"detail":{"error":"Rate limit exceeded","limit":10,"window_seconds":60,"retry_after_seconds":45}}

$ curl http://127.0.0.1:8013/me/usage -H "Authorization: Bearer $TOKEN"
{"user_id":"student","date":"2026-11-26","requests":10,"input_tokens":40,"output_tokens":304,"cost_usd":0.000188,"budget_usd":1.0,"budget_remaining_usd":0.999812,"budget_used_pct":0.0}
```

10 request đầu trong phút được 200, từ request thứ 11 bị 429 kèm `Retry-After`.

### Exercise 4.4: Cost guard implementation

Bản mẫu (`04-api-gateway/production/cost_guard.py`) cộng token theo user trong memory, $1/ngày/user, global $10/ngày (vượt global → 503), cảnh báo ở 80 %. Cách tôi làm ở Part 6 (`06-lab-complete/app/cost_guard.py`):

- **Lưu trong Redis** để mọi worker/instance dùng chung và không mất khi restart: key `cost:daily:YYYY-MM-DD` (TTL 2 ngày) và `cost:monthly:YYYY-MM` (TTL 32 ngày). Key theo ngày/tháng nên **tự reset đầu kỳ** mà không cần cron.
- `check_budget()` gọi **trước** LLM: `MGET` 2 key; ≥ `DAILY_BUDGET_USD` hoặc ≥ `MONTHLY_BUDGET_USD` → **402 Payment Required**.
- `record_cost()` gọi **sau** LLM: `cost = in_tokens/1000 × $0.00015 + out_tokens/1000 × $0.0006`, cộng bằng `INCRBYFLOAT` (atomic, không race giữa worker) trong 1 pipeline cùng `EXPIRE`.
- Redis lỗi lúc check → 503 (fail closed, không cho tiêu tiền khi không kiểm soát được); lỗi lúc ghi thì bỏ qua để không làm hỏng response đã có.
- Script chấm xác nhận: budget `0.000001` → **402 ở request thứ 1** sau khi request đầu đã cộng chi phí.

So với lời giải trong CODE_LAB (check-and-increment bằng chi phí *ước tính*), cách check trước / ghi sau dùng chi phí *thật* theo token thực tế. Đổi lại có thể vượt budget tối đa bằng chi phí của các request đang chạy song song, chấp nhận được với ngân sách theo ngày.

---

## Part 5: Scaling & Reliability

### Exercise 5.1: Health checks (`05-scaling-reliability/develop`)

- **`/health` = liveness:** "process còn sống không?". Trả 200 + uptime, version, % memory (psutil), không phụ thuộc dependency bên ngoài. Fail thì platform **restart** container.
- **`/ready` = readiness:** "có nên nhận traffic không?". Trả 503 khi đang khởi động/đang tắt (`_is_ready=False`) hoặc dependency (Redis/DB) chết. Fail thì LB **ngừng route** tới instance đó nhưng **không restart** (restart không chữa được Redis chết, chỉ gây restart loop).
- Ở Part 6, `/health` luôn 200 kể cả khi Redis chết, còn `/ready` ping Redis (503 khi mất) và trả 503 ngay khi bắt đầu shutdown.

Chạy trong container Linux (`python:3.11-slim`) vì Windows không gửi được SIGTERM:

```text
$ GET /health
200 {"status":"ok","uptime_seconds":1.3,"version":"1.0.0","environment":"development","timestamp":"2026-11-26T15:34:33.066344+00:00","checks":{"memory":{"status":"ok","used_percent":38.3}}}
$ GET /ready
200 {"ready":true,"in_flight_requests":1}
```

### Exercise 5.2: Graceful shutdown

Bản develop dùng `lifespan`: lúc shutdown đặt `_is_ready=False` (readiness 503), chờ `_in_flight_requests` về 0 (tối đa 30 s) rồi thoát; `uvicorn.run(..., timeout_graceful_shutdown=30)`. Handler `signal.signal(SIGTERM, handle_sigterm)` chỉ ghi log, việc tắt do uvicorn làm.

Test: gửi `POST /ask` rồi 50 ms sau `kill -TERM`:

```text
$ kill -TERM 13   (50 ms sau khi POST /ask bắt đầu)
in-flight request: {'status': 200, 'body': '{"answer":"Đây là câu trả lời từ AI agent (mock). ..."}', 'ms': 3090}
app exit code: 0
--- app log:
INFO:     Shutting down                                         ← nhận SIGTERM, ngừng nhận kết nối mới
INFO:     127.0.0.1:46474 - "POST /ask?question=Long%20task HTTP/1.1" 200 OK   ← request đang chạy vẫn xong
INFO:     Waiting for application shutdown.
2026-11-26 15:36:27,748 INFO 🔄 Graceful shutdown initiated...
2026-11-26 15:36:27,748 INFO ✅ Shutdown complete
INFO:     Finished server process [13]
```

Request đang chạy hoàn thành với 200, process thoát với exit code 0. (Lần thử đầu tôi gửi SIGTERM khi client còn chưa kịp kết nối, nên nhận "connection refused". Đó chính là trường hợp kết nối mới sau SIGTERM bị từ chối, đúng như thiết kế.)

**Bài học áp dụng cho Part 6:** chạy script chấm trong Linux lần đầu, có 1 lần mục graceful bị ❌ "request đang chạy bị cắt ngang". Nguyên nhân: SIGTERM tới trước khi worker kịp `accept()` kết nối đang nằm trong hàng đợi của kernel, uvicorn đóng listening socket và kết nối đó bị reset. Tôi thêm bước **drain**: khi nhận SIGTERM, `/ready` trả 503 ngay và worker vẫn nhận nốt kết nối trong `SHUTDOWN_DRAIN_SECONDS=0.5` rồi mới gọi lại handler gốc của uvicorn (giống `preStop` sleep của Kubernetes). Sau đó 26/26 lần thử đều 200, kể cả request gửi **sau** SIGTERM 0.2 s; tắt hết trong ~0.8–1.3 s.

### Exercise 5.3: Stateless design

`05-scaling-reliability/production/app.py` lưu session/history trong Redis (`session:{id}`, TTL 1 h, giữ 20 message cuối) thay vì dict trong RAM. Lý do: khi scale nhiều instance sau LB, mỗi instance có memory riêng. Request 1 tới instance A ghi history vào RAM của A, request 2 tới instance B thì không thấy gì. Restart/deploy cũng xoá sạch RAM. Đưa state ra Redis thì instance nào cũng đọc được, và instance có thể bị kill/thay bất cứ lúc nào.

Part 6 áp dụng cùng nguyên tắc: rate limit (sorted set), cost (INCRBYFLOAT), history (list) đều ở Redis. Script chấm xác nhận "restart agent vẫn bị 429".

### Exercise 5.4: Load balancing (`docker compose -p k5-day14-scaling up -d --build --scale agent=3`)

```text
k5-day14-scaling-agent-1  Up (healthy)
k5-day14-scaling-agent-2  Up (healthy)
k5-day14-scaling-agent-3  Up (healthy)
k5-day14-scaling-nginx-1  Up            0.0.0.0:8080->80
k5-day14-scaling-redis-1  Up (healthy)

10 request POST /chat → header X-Served-By (Nginx thêm $upstream_addr):
Request 1 -> 172.18.0.5:8000      Request 6  -> 172.18.0.5:8000
Request 2 -> 172.18.0.4:8000      Request 7  -> 172.18.0.3:8000
Request 3 -> 172.18.0.5:8000      Request 8  -> 172.18.0.4:8000
Request 4 -> 172.18.0.3:8000      Request 9  -> 172.18.0.5:8000
Request 5 -> 172.18.0.4:8000      Request 10 -> 172.18.0.3:8000
```

Nginx phân tán đều cho cả 3 instance (Docker DNS `agent` trả về 3 IP, Nginx round-robin). `proxy_next_upstream error timeout http_503` giúp instance chết hoặc trả 503 bị bỏ qua, request được thử lại ở instance khác.

### Exercise 5.5: Test stateless (`python test_stateless.py`)

```text
Session ID: aed43895-f3bb-4451-9303-92131a32b82c
Request 1: [instance-f0051f]  Q: What is Docker?
Request 2: [instance-d875b4]  Q: Why do we need containers?
Request 3: [instance-71cac7]  Q: What is Kubernetes?
Request 4: [instance-f0051f]  Q: How does load balancing work?
Request 5: [instance-d875b4]  Q: What is Redis used for?
Total requests: 5
Instances used: {'instance-d875b4', 'instance-71cac7', 'instance-f0051f'}
✅ All requests served despite different instances!
--- Conversation History ---
Total messages: 10
✅ Session history preserved across all instances via Redis!
```

**Giải thích:** 5 câu của cùng một session đi qua cả 3 instance khác nhau, nhưng history đủ 10 message (5 user + 5 assistant), vì không instance nào giữ state. Mỗi request đọc/ghi session trong Redis.

Script không tự tắt instance, nên tôi làm thêm bước "kill 1 instance" theo CODE_LAB:

```text
$ docker stop k5-day14-scaling-agent-2          (sau 1 request "Before kill")
After kill 1 -> served_by instance-d875b4 [200]
After kill 2 -> served_by instance-71cac7 [200]
After kill 3 -> served_by instance-d875b4 [200]
After kill 4 -> served_by instance-71cac7 [200]
history count: 10 ['Before kill', 'After kill 1', 'After kill 2', 'After kill 3', 'After kill 4']
```

Mất 1 instance, traffic tự chuyển sang 2 instance còn lại, không lỗi, conversation vẫn liền mạch. Dọn: `docker compose -p k5-day14-scaling down`.

---

## Part 6: Final Project — `check_production_ready.py`

Code nằm trong [`06-lab-complete/`](06-lab-complete/): `app/config.py` (env), `auth.py` (401), `redis_client.py` (kết nối lazy + `redis_healthy()`), `rate_limiter.py` (sorted set sliding window, 429 + `Retry-After`), `cost_guard.py` (402), `main.py` (log JSON, `/health`, `/ready`, error handler không lộ stack trace, lifespan shutdown, history trong Redis), `Dockerfile` (multi-stage venv, non-root, HEALTHCHECK, `exec uvicorn` là PID 1), `docker-compose.yml` (agent + redis có healthcheck), `.dockerignore`, `.env.example`, `railway.toml`, `render.yaml`.

Chạy `python check_production_ready.py` (bản đầy đủ, có Docker, script **không sửa**) trong **WSL2 Ubuntu**, Python 3.11 (`os.name = posix`), Docker Desktop bật WSL integration:

```text
  📋 Checklist Deliverable
     ✅ Dockerfile (multi-stage, < 500 MB)
     ✅ docker-compose.yml (agent + redis)
     ✅ .dockerignore
     ✅ Health check endpoint (GET /health)
     ✅ Readiness endpoint (GET /ready)
     ✅ API Key authentication
     ✅ Rate limiting
     ✅ Cost guard
     ✅ Config từ environment variables
     ✅ Structured logging
     ✅ Graceful shutdown
     ✅ Public URL ready (Railway / Render config)
----------------------------------------------------------------
  Result: 12/12 tiêu chí đạt · 43/43 checks passed
  🎉 PASS 12/12 — PRODUCTION READY! Deploy nào!
```

Một số check chi tiết trong cùng lần chạy:

```text
     ✅ Docker: build image thành công — 44s
     ✅ Docker: image < 500 MB — 63 MB
     ✅ Docker: container chạy được, GET /health → 200
     ✅ Khi chạy: Redis mất kết nối → /ready 503 (còn /health vẫn 200)
     ✅ Khi chạy: thiếu / sai API key → 401
     ✅ Code trả HTTP 429 khi vượt giới hạn
     ✅ Khi chạy: vượt giới hạn → 429 — 429 sau 5 request thành công (RATE_LIMIT_PER_MINUTE=5)
     ✅ Khi chạy: state nằm trong Redis — restart agent vẫn bị 429
     ✅ Code trả HTTP 402 khi hết budget
     ✅ Khi chạy: hết budget → 402 — 402 ở request thứ 1
     ✅ Khi chạy: mọi dòng log của app là JSON hợp lệ — 17 dòng JSON
     ✅ Khi chạy: SIGTERM lúc đang có request → request vẫn 200, process tự thoát — exit code 0
     ✅ Docker: `docker stop` tắt êm (exit code 0, < 10s) — exit code 0, 1.6s
```

Trước đó, khi chạy trên Windows, tiêu chí 11 báo ⚠️ vì Python Windows không gửi được SIGTERM. Chạy thử trong container Linux thì có 1 lần mục graceful bị ❌: request đang chạy bị reset khi SIGTERM tới trước lúc worker kịp `accept()`. Tôi đã sửa bằng bước drain (xem Exercise 5.2).

Đo thêm `docker stop` 11 lần trên image cuối: luôn exit 0, phần lớn 1.5–2.9 s. App tắt xong ~0.65–0.95 s sau SIGTERM (gồm 0.5 s drain), phần còn lại là độ trễ của Docker Desktop.

**Kiểm tra thêm thủ công (Functional + error handling)**, image cuối + Redis, `AGENT_API_KEY=test-key`, cổng 8031:

```text
$ POST /ask {"user_id":"test","question":"Hello"} + key
{"question":"Hello","answer":"Tôi là AI agent được deploy lên cloud. ...","user_id":"test","usage":{"input_tokens":1,"output_tokens":17,"cost_usd":1.035e-05},"history_messages":2,"request_id":"93260c372c15"} [200]
$ POST /ask {"invalid":"data"} + key
{"error":"invalid_request","detail":[{"field":"question","msg":"Field required"}]} [422]
$ POST /ask {"question":""} + key
{"error":"invalid_request","detail":[{"field":"question","msg":"String should have at least 1 character"}]} [422]
$ POST /ask (body không phải JSON) + key
{"error":"invalid_request","detail":[{"field":"0","msg":"JSON decode error"}]} [422]
$ POST /ask không key
{"error":"Invalid or missing API key"} [401]
$ GET /ask
{"error":"Method Not Allowed"} [405]
$ thêm 10 request cùng key (RATE_LIMIT_PER_MINUTE=10)
200 200 200 200 200 200 200 200 200 429
HTTP/1.1 429 Too Many Requests
retry-after: 57
{"error":"Rate limit exceeded: 10 requests per 60s"}
$ docker stop <redis> ; GET /health ; GET /ready
{"status":"ok","environment":"staging"} [200]
{"error":"Redis unavailable"} [503]
--- log (mỗi dòng 1 JSON):
{"ts": "2026-11-26T16:28:41.910+00:00", "lvl": "INFO", "logger": "agent", "event": "startup", "environment": "staging", "port": 8000, "rate_limit_per_minute": 10, "redis_ok": true}
{"ts": "2026-11-26T16:28:42.261+00:00", "lvl": "INFO", "logger": "agent", "event": "request", "request_id": "2bce82912980", "method": "GET", "path": "/health", "status": 200, "ms": 4.1}
```

Mọi lỗi trả JSON `{"error": ...}` với mã rõ ràng (401/402/405/422/429/503). Exception không lường trước được `unhandled_error_handler` bắt, trả `500 {"error":"internal_server_error"}` và chỉ ghi tên lớp exception vào log JSON, không đưa stack trace ra response.

---

## AI log

Theo [RULES.md](RULES.md) mục 1. Toàn bộ bài được làm với trợ lý AI **Claude (Claude Code, Anthropic)**; tôi giao việc, đọc lại code, chạy lệnh và tự kiểm tra kết quả.

| # | Hỏi / giao việc gì | AI trả lại gì | Tôi kiểm tra / sửa thế nào |
|---|---|---|---|
| 1 | Hoàn thiện các TODO Part 6 theo bảng "Script chấm dựa vào..." | Code `config/auth/redis_client/rate_limiter/cost_guard/main`, Dockerfile, compose, `.dockerignore`, `.env.example`, `railway.toml`, `render.yaml` | Chạy `check_production_ready.py --static-only` rồi bản đầy đủ có Docker: 42/42 check đạt, image 63 MB, `docker stop` 3.5 s exit 0. Đọc lại từng file để giải thích được (vd vì sao `auto_error=False`, vì sao `exec` trong CMD). |
| 2 | Chạy benchmark Part 7 Bước 1 | Lần đầu đo bằng Python Windows cho kết quả vô lý (p99 12.9 s khi `MOCK_SLOW_RATE=0`) | AI chỉ ra outlier trùng mốc TCP SYN retransmit; tôi xoá report đó và đo lại toàn bộ trong container `python:3.11-slim`. Số trong báo cáo là lần đo lại. |
| 3 | Sửa KB để v2 đạt 23/23 | 2 entry mới (JWT, HPA) viết bằng lời riêng | Grep `golden_dataset.jsonl` để chắc trigger mới không trùng câu khác; eval `--baseline` báo 0 regression. Không sửa golden dataset. |
| 4 | Stack observability không chạy (agent crash `No module named 'uvicorn'`) | Chẩn đoán: user `agent` có HOME `/app` nên Python tìm package ở `/app/.local` | Thêm `ENV PYTHONUSERBASE=/home/agent/.local` vào `production/Dockerfile`, rebuild, agent healthy. |
| 5 | Benchmark scaling | Phát hiện `docker compose run locust` tự kéo agent về 2 replica | Bỏ lần đo sai, chạy lại với `--no-deps`; đối chiếu `docker stats` thấy agent bị throttle ở 0.5 CPU, sửa lại kết luận "nút thắt". |
| 6 | Viết `MISSION_ANSWERS.md`, `BENCHMARK_REPORT.md` | Bản nháp từ output lệnh thật | Đối chiếu từng số với file JSON/CSV và output terminal trước khi nộp. |
