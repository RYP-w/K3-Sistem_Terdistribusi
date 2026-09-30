import json
import os
import socket
import time
from datetime import datetime, timezone
from typing import cast

import redis
from redis.exceptions import RedisError

REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
QUEUE_NAME = os.getenv("QUEUE_NAME", "flashsale:orders")
STOCK_KEY = os.getenv("STOCK_KEY", "flashsale:stock")
DELAY_MS = int(os.getenv("WORKER_DELAY_MS", "10"))

WORKER_ID = socket.gethostname()

client = redis.Redis(
    host=REDIS_HOST,
    port=REDIS_PORT,
    decode_responses=True,
)


def wait_for_redis() -> None:
    while True:
        try:
            client.ping()
            print(f"[{WORKER_ID}] Redis connected.", flush=True)
            return
        except RedisError:
            print(f"[{WORKER_ID}] Waiting for Redis...", flush=True)
            time.sleep(1)


def process_order(order: dict) -> None:
    # V1 NAIVE: deliberately non-atomic read -> check -> write.
    stock_raw = cast(str | None, client.get(STOCK_KEY))
    stock = int(stock_raw or 0)

    if stock > 0:
        # Deliberate timing gap to make the race condition observable.
        time.sleep(DELAY_MS / 1000)
        client.set(STOCK_KEY, stock - 1)
        status = "success"
    else:
        status = "rejected_out_of_stock"

    result = {
        "order_id": order["order_id"],
        "status": status,
        "worker_id": WORKER_ID,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }
    client.rpush("flashsale:results", json.dumps(result))

    print(
        f"[{WORKER_ID}] {order['order_id']} -> {status} (observed_stock={stock})",
        flush=True,
    )


def main() -> None:
    wait_for_redis()
    print(f"[{WORKER_ID}] Listening on queue '{QUEUE_NAME}'...", flush=True)

    while True:
        try:
            item = cast(
                tuple[str, str] | None,
                client.blpop([QUEUE_NAME], timeout=0),
            )
            if item is None:
                continue

            _, payload = item
            order = json.loads(payload)
            process_order(order)
        except (RedisError, json.JSONDecodeError, KeyError, ValueError) as exc:
            print(f"[{WORKER_ID}] Error: {exc}", flush=True)
            time.sleep(1)
        except KeyboardInterrupt:
            print(f"[{WORKER_ID}] Shutting down.", flush=True)
            break


if __name__ == "__main__":
    main()
