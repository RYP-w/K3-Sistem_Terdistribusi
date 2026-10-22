"""Worker: memiliki satu atau beberapa shard inventory dan menyimpan hasil akhir di MongoDB."""

import os
import socket
import time
from datetime import datetime, timezone

from pymongo.errors import PyMongoError
from redis.exceptions import RedisError

from common import ensure_group, get_redis
from db import get_logs_collection

GROUP_NAME = "shard-workers"
WORKER_ID = socket.gethostname()
LEASE_SECONDS = max(15, int(os.getenv("WORKER_LEASE_SECONDS", "30")))
LEASE_RENEW_EVERY = max(3, LEASE_SECONDS // 3)
WORKER_DELAY_MS = max(0, int(os.getenv("WORKER_DELAY_MS", "0")))

RENEW_LEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return 0
"""

PROCESS_STOCK_SCRIPT = """
local old_status = redis.call('GET', KEYS[2])
if old_status then
    return old_status
end

local stock = tonumber(redis.call('GET', KEYS[1]) or '0')
local quantity = tonumber(ARGV[1])
local status = 'rejected'

if stock >= quantity then
    redis.call('DECRBY', KEYS[1], quantity)
    status = 'success'
end

redis.call('SET', KEYS[2], status, 'EX', 604800)
return status
"""


def claim_one_shard(redis_client, shard_count, owned_shards):
    """Mengambil satu shard yang kosong; lease memungkinkan worker lain mengambil alih setelah crash."""
    for shard_id in range(1, shard_count + 1):
        if shard_id in owned_shards:
            continue
        owner_key = f"shard:owner:{shard_id}"
        if redis_client.set(owner_key, WORKER_ID, nx=True, ex=LEASE_SECONDS):
            owned_shards.add(shard_id)
            ensure_group(
                redis_client,
                f"orders:shard:{shard_id}",
                GROUP_NAME,
                start_id="0-0",
            )
            print(f"[Worker {WORKER_ID}] Claimed shard {shard_id}", flush=True)
            return shard_id
    return None


def renew_lease(redis_client, shard_id):
    return bool(redis_client.eval(
        RENEW_LEASE_SCRIPT,
        1,
        f"shard:owner:{shard_id}",
        WORKER_ID,
        LEASE_SECONDS,
    ))


def record_order(redis_client, collection, shard_id, message_id, fields):
    order_id = fields["order_id"]
    quantity = int(fields["quantity"])
    status = redis_client.eval(
        PROCESS_STOCK_SCRIPT,
        2,
        f"inventory:shard:{shard_id}",
        f"order:result:{order_id}",
        quantity,
    )

    # $setOnInsert + order_id unik membuat pencatatan MongoDB idempotent saat percobaan ulang.
    document = {
        "order_id": order_id,
        "item_name": fields.get("item_name", ""),
        "quantity": quantity,
        "status": status,
        "shard_id": shard_id,
        "worker_id": WORKER_ID,
        "created_at": fields.get("created_at", ""),
        "processed_at": datetime.now(timezone.utc).isoformat(),
    }
    collection.update_one(
        {"order_id": order_id},
        {"$setOnInsert": document},
        upsert=True,
    )

    # Berikan acknowledge hanya setelah hasil akhir tersimpan di MongoDB.
    redis_client.xack(f"orders:shard:{shard_id}", GROUP_NAME, message_id)


def read_new_messages(redis_client, shard_id):
    stream_name = f"orders:shard:{shard_id}"
    batches = redis_client.xreadgroup(
        GROUP_NAME,
        WORKER_ID,
        {stream_name: ">"},
        count=25,
    )
    return [message for _stream, messages in batches for message in messages]


def read_pending_messages(redis_client, shard_id, reclaim_state):
    """Sesekali mengambil kembali pesan pending lama dari worker yang berhenti."""
    now = time.monotonic()
    last_scan, cursor = reclaim_state.get(shard_id, (0.0, "0-0"))
    if now - last_scan < 5:
        return []

    stream_name = f"orders:shard:{shard_id}"
    next_cursor, messages, _deleted_ids = redis_client.xautoclaim(
        stream_name,
        GROUP_NAME,
        WORKER_ID,
        min_idle_time=LEASE_SECONDS * 1000,
        start_id=cursor,
        count=25,
    )
    # Saat Redis mencapai akhir daftar pending, mulai dari awal pada pemindaian berikutnya.
    next_cursor = "0-0" if next_cursor == "0-0" else next_cursor
    reclaim_state[shard_id] = (now, next_cursor)
    return messages


def main():
    redis_client = get_redis()
    collection = get_logs_collection()
    owned_shards = set()
    reclaim_state = {}
    last_renew = {}
    started_at = time.monotonic()

    print(f"[Worker {WORKER_ID}] Starting", flush=True)

    while True:
        try:
            shard_count = int(redis_client.get("simulation:shard_count") or "0")
            if shard_count < 1:
                time.sleep(1)
                continue

            # Setiap worker baru awalnya mengambil satu shard. Setelah jeda singkat saat mulai,
            # worker yang sehat dapat mengambil shard terlantar yang lease-nya telah kedaluwarsa.
            if not owned_shards:
                claim_one_shard(redis_client, shard_count, owned_shards)
            elif time.monotonic() - started_at >= 8:
                claim_one_shard(redis_client, shard_count, owned_shards)

            now = time.monotonic()
            for shard_id in list(owned_shards):
                if now - last_renew.get(shard_id, 0.0) >= LEASE_RENEW_EVERY:
                    if renew_lease(redis_client, shard_id):
                        last_renew[shard_id] = now
                    else:
                        owned_shards.discard(shard_id)
                        last_renew.pop(shard_id, None)
                        print(
                            f"[Worker {WORKER_ID}] Lost shard {shard_id}; "
                            "will look for another shard.",
                            flush=True,
                        )

            did_work = False
            for shard_id in sorted(owned_shards):
                messages = read_pending_messages(redis_client, shard_id, reclaim_state)
                messages += read_new_messages(redis_client, shard_id)
                for message_id, fields in messages:
                    try:
                        if WORKER_DELAY_MS:
                            time.sleep(WORKER_DELAY_MS / 1000.0)
                        record_order(
                            redis_client,
                            collection,
                            shard_id,
                            message_id,
                            fields,
                        )
                        did_work = True
                    except (RedisError, PyMongoError, Exception) as exc:
                        # Jangan lakukan XACK saat terjadi error. Worker lain dapat mengambil
                        # kembali entri ini nanti.
                        print(
                            f"[Worker {WORKER_ID}] Error on {message_id}: {exc}",
                            flush=True,
                        )

            if not did_work:
                time.sleep(0.03)

        except Exception as exc:
            print(f"[Worker {WORKER_ID}] Temporary error: {exc}", flush=True)
            time.sleep(1)


if __name__ == "__main__":
    main()
