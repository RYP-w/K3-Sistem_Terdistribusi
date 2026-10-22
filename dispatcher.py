"""Dispatcher: memindahkan order masuk ke Redis Stream khusus setiap shard."""

import os
import socket
import time

from common import ensure_group, get_redis

INCOMING_STREAM = "orders:incoming"
GROUP_NAME = "dispatchers"
CONSUMER_NAME = f"dispatcher-{socket.gethostname()}"
ROUTE_ORDER_SCRIPT = """
local previous = redis.call('GET', KEYS[1])
if previous then
    return tonumber(previous)
end

local shard_count = tonumber(ARGV[1])
local order_id = ARGV[2]
local item_name = ARGV[3]
local quantity = ARGV[4]
local created_at = ARGV[5]
local last_shard = tonumber(redis.call('GET', KEYS[2]) or '0')
local selected = nil

-- Prefer a shard that still has stock; rotate the starting position each time.
for offset = 1, shard_count do
    local shard_id = ((last_shard + offset - 1) % shard_count) + 1
    local stock = tonumber(redis.call('GET', 'inventory:shard:' .. shard_id) or '0')
    if stock > 0 then
        selected = shard_id
        break
    end
end

-- Keep routing even after all stock is gone so every order can get a final log.
if not selected then
    selected = (last_shard % shard_count) + 1
end

redis.call('XADD', 'orders:shard:' .. selected, '*',
    'order_id', order_id,
    'item_name', item_name,
    'quantity', quantity,
    'created_at', created_at
)
redis.call('SET', KEYS[1], tostring(selected), 'EX', 604800)
redis.call('SET', KEYS[2], selected)
return selected
"""


def route_order(redis_client, fields, shard_count):
    order_id = fields["order_id"]
    return redis_client.eval(
        ROUTE_ORDER_SCRIPT,
        2,
        f"dispatch:route:{order_id}",
        "simulation:next_shard",
        shard_count,
        order_id,
        fields["item_name"],
        int(fields["quantity"]),
        fields.get("created_at", ""),
    )


def handle_message(redis_client, message_id, fields, shard_count):
    route_order(redis_client, fields, shard_count)
    redis_client.xack(INCOMING_STREAM, GROUP_NAME, message_id)


def main():
    redis_client = get_redis()
    print(f"[Dispatcher] Starting as {CONSUMER_NAME}", flush=True)
    ensure_group(redis_client, INCOMING_STREAM, GROUP_NAME, start_id="0-0")
    last_pending_scan = 0.0

    while True:
        try:
            shard_count = int(redis_client.get("simulation:shard_count") or "0")
            if shard_count < 1:
                time.sleep(1)
                continue

            # Pulihkan order yang tertinggal dalam status pending karena dispatcher berhenti
            # secara tidak terduga.
            now = time.monotonic()
            if now - last_pending_scan >= 5:
                last_pending_scan = now
                try:
                    _, pending, _ = redis_client.xautoclaim(
                        INCOMING_STREAM,
                        GROUP_NAME,
                        CONSUMER_NAME,
                        min_idle_time=30000,
                        start_id="0-0",
                        count=100,
                    )
                    for message_id, fields in pending:
                        handle_message(redis_client, message_id, fields, shard_count)
                except Exception:
                    # Daftar pending yang kosong/tidak ada adalah hal normal; pembacaan
                    # order masuk tetap dilanjutkan.
                    pass

            batches = redis_client.xreadgroup(
                GROUP_NAME,
                CONSUMER_NAME,
                {INCOMING_STREAM: ">"},
                count=100,
                block=1000,
            )
            for _stream_name, messages in batches:
                for message_id, fields in messages:
                    try:
                        handle_message(redis_client, message_id, fields, shard_count)
                    except Exception:
                        print(
                            f"[Dispatcher] Could not route message {message_id}; "
                            "it remains pending for retry.",
                            flush=True,
                        )
        except Exception as exc:
            print(f"[Dispatcher] Temporary error: {exc}", flush=True)
            time.sleep(1)


if __name__ == "__main__":
    main()
