import argparse
import json
import time
import uuid

import redis

QUEUE_NAME = "flashsale:orders"
RESULTS_KEY = "flashsale:results"


def main() -> None:
    parser = argparse.ArgumentParser(description="Naive flash-sale load generator")
    parser.add_argument("--orders", type=int, required=True)
    parser.add_argument("--redis-host", default="localhost")
    parser.add_argument("--redis-port", type=int, default=6379)
    args = parser.parse_args()

    if args.orders <= 0:
        raise SystemExit("--orders must be > 0")

    client = redis.Redis(
        host=args.redis_host,
        port=args.redis_port,
        decode_responses=True,
    )
    client.ping()

    start_results = client.llen(RESULTS_KEY)
    start = time.perf_counter()

    for _ in range(args.orders):
        order = {
            "order_id": str(uuid.uuid4()),
            "qty": 1,
        }
        client.rpush(QUEUE_NAME, json.dumps(order))

    enqueue_elapsed = time.perf_counter() - start

    print(f"Submitted orders : {args.orders}")
    print(f"Enqueue time     : {enqueue_elapsed:.3f} s")
    print("Waiting for workers to finish...")

    target = start_results + args.orders
    while client.llen(RESULTS_KEY) < target:
        time.sleep(0.1)

    total = client.llen(RESULTS_KEY)
    print(f"Worker results   : {total}")


if __name__ == "__main__":
    main()
