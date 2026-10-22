"""Fungsi pembantu Redis yang digunakan oleh Gateway, Dispatcher, dan Worker."""

import os
import time

import redis
from redis.exceptions import ResponseError


def get_redis():
    """Membuat koneksi Redis menggunakan variabel lingkungan."""
    return redis.Redis(
        host=os.getenv("REDIS_HOST", "localhost"),
        port=int(os.getenv("REDIS_PORT", "6379")),
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=5,
        health_check_interval=30,
    )


def ensure_group(client, stream_name, group_name, start_id="0-0"):
    """Membuat grup konsumen jika grup tersebut belum ada."""
    try:
        client.xgroup_create(
            name=stream_name,
            groupname=group_name,
            id=start_id,
            mkstream=True,
        )
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


def wait_for_redis(client, timeout_seconds=60):
    """Menunggu hingga Redis siap digunakan."""
    end_time = time.monotonic() + timeout_seconds
    while time.monotonic() < end_time:
        try:
            if client.ping():
                return True
        except redis.RedisError:
            time.sleep(1)
    return False
