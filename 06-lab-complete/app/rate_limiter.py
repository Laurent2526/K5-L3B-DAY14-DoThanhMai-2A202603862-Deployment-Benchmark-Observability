"""
Rate limiting (tiêu chí 7).

  • Mỗi API key tối đa RATE_LIMIT_PER_MINUTE request trong 60 giây (sliding window)
  • Vượt giới hạn → HTTP 429 kèm header Retry-After
  • State lưu trong Redis (sorted set) để mọi worker / instance dùng chung và vẫn
    còn sau khi restart agent
"""
import hashlib
import math
import time
import uuid

import redis
from fastapi import HTTPException

from app.config import settings
from app.redis_client import r

WINDOW_SECONDS = 60


def _bucket_key(key: str) -> str:
    # Không lưu API key thô trong Redis, chỉ lưu hash
    return "ratelimit:" + hashlib.sha256(key.encode()).hexdigest()[:16]


def check_rate_limit(key: str) -> None:
    limit = settings.rate_limit_per_minute
    bucket = _bucket_key(key)
    now = time.time()

    try:
        # Bước 1: xoá request cũ ngoài cửa sổ + đếm, trong một round-trip
        pipe = r.pipeline()
        pipe.zremrangebyscore(bucket, 0, now - WINDOW_SECONDS)
        pipe.zcard(bucket)
        _, count = pipe.execute()

        if count >= limit:
            oldest = r.zrange(bucket, 0, 0, withscores=True)
            retry_after = WINDOW_SECONDS
            if oldest:
                retry_after = max(1, math.ceil(oldest[0][1] + WINDOW_SECONDS - now))
            raise HTTPException(
                status_code=429,
                detail=f"Rate limit exceeded: {limit} requests per {WINDOW_SECONDS}s",
                headers={"Retry-After": str(retry_after)},
            )

        # Bước 2: ghi nhận request này (member duy nhất để 2 request cùng timestamp không đè nhau)
        pipe = r.pipeline()
        pipe.zadd(bucket, {f"{now}:{uuid.uuid4().hex[:8]}": now})
        pipe.expire(bucket, WINDOW_SECONDS + 1)
        pipe.execute()
    except redis.RedisError:
        # Không có Redis thì không kiểm soát được rate → từ chối thay vì cho qua vô hạn
        raise HTTPException(status_code=503, detail="Rate limiter unavailable")
