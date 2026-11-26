"""
Production AI Agent — Part 6 Final Project

Luồng xử lý POST /ask:
    verify_api_key (401) → check_rate_limit (429) → check_budget (402)
    → gọi LLM → record_cost → lưu history vào Redis → trả lời

Kiểm tra:
    python check_production_ready.py
"""
import asyncio
import json
import logging
import signal
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import redis
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth import verify_api_key
from app.config import settings
from app.cost_guard import check_budget, estimate_tokens, record_cost
from app.rate_limiter import check_rate_limit
from app.redis_client import r, redis_healthy
from utils.mock_llm import ask as llm_ask

HISTORY_MAX_MESSAGES = 20
HISTORY_TTL_SECONDS = 24 * 3600


# ─────────────────────────────────────────────────────────
# Structured logging — mỗi dòng log là 1 JSON object
# ─────────────────────────────────────────────────────────
class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "lvl": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }
        payload.update(getattr(record, "fields", {}))
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(payload, ensure_ascii=False, default=str)


def _build_logger() -> logging.Logger:
    log = logging.getLogger("agent")
    log.setLevel(settings.log_level)
    log.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    log.addHandler(handler)
    log.propagate = False
    return log


logger = _build_logger()


def log_event(event: str, level: int = logging.INFO, **fields) -> None:
    logger.log(level, event, extra={"fields": fields})


# ─────────────────────────────────────────────────────────
# Graceful shutdown
#   uvicorn tự xử lý SIGTERM: đóng listening socket, chờ request đang chạy xong,
#   chạy phần sau `yield` của lifespan rồi thoát với exit code 0.
#   Vấn đề: kết nối đã vào hàng đợi accept của kernel nhưng worker chưa kịp
#   accept() sẽ bị reset khi socket đóng. Vì vậy khi nhận SIGTERM ta "drain"
#   trước: /ready trả 503 ngay (LB ngừng gửi traffic mới), vẫn nhận nốt kết nối
#   đang chờ trong SHUTDOWN_DRAIN_SECONDS, rồi mới gọi lại handler gốc của uvicorn.
# ─────────────────────────────────────────────────────────
_draining = False


def _install_drain_handler() -> None:
    loop = asyncio.get_running_loop()
    previous = signal.getsignal(signal.SIGTERM)   # handler của uvicorn (đã cài trước lifespan)
    if not callable(previous):
        return

    def on_sigterm(signum, frame):
        global _draining
        if _draining:                              # SIGTERM lần 2 → để uvicorn xử lý ngay
            previous(signum, frame)
            return
        _draining = True
        log_event("sigterm", drain_seconds=settings.shutdown_drain_seconds)
        # Không được gọi lại handler cũ thì uvicorn sẽ không bao giờ tắt
        loop.call_soon_threadsafe(loop.call_later, settings.shutdown_drain_seconds,
                                  previous, signum, frame)

    try:
        signal.signal(signal.SIGTERM, on_sigterm)
    except ValueError:                             # không ở main thread (vd test client)
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    _install_drain_handler()
    log_event("startup", environment=settings.environment, port=settings.port,
              rate_limit_per_minute=settings.rate_limit_per_minute,
              redis_ok=redis_healthy())
    yield
    log_event("shutdown", reason="SIGTERM/lifespan", note="in-flight requests completed")
    try:
        r.close()
    except Exception:
        pass


app = FastAPI(
    title="Production AI Agent",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if settings.environment == "production" else "/docs",
    redoc_url=None,
)


# ─────────────────────────────────────────────────────────
# Middleware — request_id + log mỗi request
# ─────────────────────────────────────────────────────────
@app.middleware("http")
async def log_requests(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        log_event("request", request_id=request_id, method=request.method,
                  path=request.url.path, status=status,
                  ms=round((time.perf_counter() - start) * 1000, 1))


# ─────────────────────────────────────────────────────────
# Error handling — mã lỗi rõ ràng, không lộ stack trace
# ─────────────────────────────────────────────────────────
@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    errors = [{"field": ".".join(str(p) for p in e["loc"][1:]) or "body", "msg": e["msg"]}
              for e in exc.errors()]
    return JSONResponse(status_code=422,
                        content={"error": "invalid_request", "detail": errors})


@app.exception_handler(StarletteHTTPException)
async def http_error_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(status_code=exc.status_code,
                        content={"error": exc.detail}, headers=exc.headers)


@app.exception_handler(Exception)
async def unhandled_error_handler(request: Request, exc: Exception):
    log_event("unhandled_error", logging.ERROR, error_type=type(exc).__name__,
              request_id=getattr(request.state, "request_id", None))
    return JSONResponse(status_code=500, content={"error": "internal_server_error"})


# ─────────────────────────────────────────────────────────
# Endpoints
# ─────────────────────────────────────────────────────────
class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    user_id: str = Field("anonymous", min_length=1, max_length=64)


@app.get("/")
def root():
    return {"service": "production-ai-agent", "endpoints": ["/health", "/ready", "POST /ask"]}


@app.get("/health")
def health():
    """Liveness: process còn sống → 200, không phụ thuộc Redis."""
    return {"status": "ok", "environment": settings.environment}


@app.get("/ready")
def ready():
    """Readiness: chỉ nhận traffic khi Redis kết nối được và không đang tắt."""
    if _draining:
        raise HTTPException(status_code=503, detail="Shutting down")
    if not redis_healthy():
        raise HTTPException(status_code=503, detail="Redis unavailable")
    return {"status": "ready"}


@app.post("/ask")
def ask(body: AskRequest, request: Request, api_key: str = Depends(verify_api_key)):
    check_rate_limit(api_key)   # 429
    check_budget()              # 402

    answer = llm_ask(body.question)

    input_tokens, output_tokens = estimate_tokens(body.question), estimate_tokens(answer)
    cost = record_cost(input_tokens, output_tokens)

    # Mở rộng: conversation history trong Redis (stateless), best-effort
    history_key = f"history:{body.user_id}"
    try:
        pipe = r.pipeline()
        pipe.rpush(history_key,
                   json.dumps({"role": "user", "content": body.question}, ensure_ascii=False),
                   json.dumps({"role": "assistant", "content": answer}, ensure_ascii=False))
        pipe.ltrim(history_key, -HISTORY_MAX_MESSAGES, -1)
        pipe.expire(history_key, HISTORY_TTL_SECONDS)
        pipe.llen(history_key)
        history_len = pipe.execute()[-1]
    except redis.RedisError:
        history_len = None

    log_event("llm_call", request_id=request.state.request_id, user_id=body.user_id,
              input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=round(cost, 8))
    return {
        "question": body.question,
        "answer": answer,
        "user_id": body.user_id,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                  "cost_usd": round(cost, 8)},
        "history_messages": history_len,
        "request_id": request.state.request_id,
    }
