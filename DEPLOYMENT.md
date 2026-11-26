# Deployment Information

> Agent được deploy là agent Part 6 trong `06-lab-complete/` (K5: Part 3 deploy luôn agent Part 6).
> **Còn lại trước khi nộp:** chụp ba ảnh trong `screenshots/`.

Railway project `day14-agent`, environment `production`: service **`agent`** (● Online, region US East `iad`) + **`Redis`** (● Online, volume `redis-volume`).

## Public URL

<https://agent-production-60a8ca8e.up.railway.app>

## Platform

Railway (nền tảng chính) — build bằng `06-lab-complete/Dockerfile` theo `06-lab-complete/railway.toml`.
Redis: Railway Redis service trong cùng project, agent đọc qua biến `REDIS_URL`.

Phương án dự phòng: Render Blueprint `06-lab-complete/render.yaml` (web service Docker + Key Value/Redis, `AGENT_API_KEY` dùng `sync: false`).

## Cách deploy (Railway)

```bash
cd 06-lab-complete
railway login
railway init                       # tạo project mới
railway add --database redis       # thêm Redis vào project
railway up . --path-as-root --service agent   # chỉ upload thư mục này → build 06-lab-complete/Dockerfile
# Đặt biến cho service agent (giá trị key KHÔNG ghi vào repo):
railway variables --set "AGENT_API_KEY=$(python -c 'import secrets;print(secrets.token_urlsafe(32))')" \
                  --set 'REDIS_URL=${{Redis.REDIS_URL}}' \
                  --set ENVIRONMENT=production --set RATE_LIMIT_PER_MINUTE=10 \
                  --set DAILY_BUDGET_USD=1.0 --set MONTHLY_BUDGET_USD=10.0
railway domain                     # sinh public URL
```

`PORT` do Railway tự cấp; `CMD` trong Dockerfile nghe theo `${PORT:-8000}`.

> Lưu ý: chạy `railway up` không có `--path-as-root` sẽ upload cả repo từ gốc và build nhầm `Dockerfile` ở gốc (ví dụ Go), nên build fail. Lần deploy hiện tại (deployment `9641d240`) dùng `--path-as-root`.

## Environment Variables Set (trên nền tảng, không có trong code)

| Biến | Giá trị / nguồn |
|---|---|
| `PORT` | Railway tự cấp |
| `REDIS_URL` | tham chiếu `${{Redis.REDIS_URL}}` của Redis service |
| `AGENT_API_KEY` | chuỗi ngẫu nhiên 32 byte, chỉ lưu trên Railway |
| `ENVIRONMENT` | `production` |
| `RATE_LIMIT_PER_MINUTE` | `10` |
| `DAILY_BUDGET_USD` / `MONTHLY_BUDGET_USD` | `1.0` / `10.0` |
| `LOG_LEVEL` | mặc định `INFO` |

## Test Commands (4 lệnh tự kiểm CP6 — chỉ in mã HTTP, không lộ key)

```bash
export BASE='https://agent-production-60a8ca8e.up.railway.app'
read -rsp 'API key trên Railway: ' AGENT_API_KEY
echo

curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/health"     # 200
curl -sS -o /dev/null -w '%{http_code}\n' "$BASE/ready"      # 200
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -d '{"question":"Hello"}'   # 401
curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$BASE/ask" -H 'Content-Type: application/json' -H "X-API-Key: $AGENT_API_KEY" -d '{"question":"Hello"}'   # 200
```

Kết quả:

```text
200
200
401
200
```

Response mẫu khi có key:

```json
{"question":"What is deployment?","answer":"Deployment là quá trình đưa code từ máy bạn lên server để người khác dùng được.","user_id":"test","usage":{"input_tokens":4,"output_tokens":19,"cost_usd":1.2e-05},"history_messages":2,"request_id":"624331e86ad6"}
```

Rate limit trên cloud (state trong Railway Redis). 12 request tiếp theo cùng key, sau 2 request ở trên:

```text
200 200 200 200 200 200 200 200 429 429 429 429
```

10 request/phút đầu được 200, từ request thứ 11 bị 429.

Kiểm tra thêm bằng script chấm: `python check_production_ready.py --public-url $BASE`

```text
✅ Public URL: GET https://agent-production-60a8ca8e.up.railway.app/health → 200
```

## Screenshots

- [Deployment dashboard](screenshots/dashboard.png)
- [Service running](screenshots/running.png)
- [Test results](screenshots/test.png)
