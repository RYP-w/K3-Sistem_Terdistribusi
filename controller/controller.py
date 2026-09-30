import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import cast

import redis
from redis.exceptions import RedisError

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config.json"

DEFAULT_CONFIG = {
    "worker_count": 4,
    "product_name": "flashsale_tas",
    "stock": 100,
    "order_count": 500,
}


def load_config() -> dict:
    if not CONFIG_PATH.exists():
        save_config(DEFAULT_CONFIG)
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def save_config(config: dict) -> None:
    CONFIG_PATH.write_text(
        json.dumps(config, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def run_compose(*args: str) -> None:
    command = ["docker", "compose", *args]
    subprocess.run(command, cwd=ROOT, check=True)


def redis_client() -> redis.Redis:
    return redis.Redis(host="localhost", port=6379, decode_responses=True)


def wait_for_redis() -> redis.Redis:
    client = redis_client()
    while True:
        try:
            client.ping()
            return client
        except RedisError:
            print("Waiting for Redis...")
            time.sleep(1)


def prepare_environment(config: dict) -> None:
    run_compose("up", "-d", "redis")
    client = wait_for_redis()
    client.set("flashsale:stock", config["stock"])
    client.delete("flashsale:orders", "flashsale:results")


def start_workers(config: dict) -> None:
    run_compose(
        "up",
        "-d",
        "--build",
        "--scale",
        f"worker={config['worker_count']}",
        "worker",
    )


def run_simulation(config: dict) -> None:
    prepare_environment(config)
    start_workers(config)

    print("\nStarting load generator...\n")
    simulator = ROOT / "simulator" / "load_generator.py"
    python = sys.executable
    subprocess.run(
        [python, str(simulator), "--orders", str(config["order_count"])],
        cwd=ROOT,
        check=True,
    )

    client = redis_client()
    stock_final = int(cast(str | None, client.get("flashsale:stock")) or 0)
    results = cast(list[str], client.lrange("flashsale:results", 0, -1))
    success = 0
    rejected = 0

    for raw in results:
        item = json.loads(raw)
        if item.get("status") == "success":
            success += 1
        elif item.get("status") == "rejected_out_of_stock":
            rejected += 1

    oversell = max(0, success - config["stock"])

    print("\n========== RESULT ==========")
    print(f"Product        : {config['product_name']}")
    print(f"Initial stock  : {config['stock']}")
    print(f"Orders         : {config['order_count']}")
    print(f"Success        : {success}")
    print(f"Rejected       : {rejected}")
    print(f"Final stock    : {stock_final}")
    print(f"Oversell       : {oversell}")
    print("============================")


def change_int(config: dict, field: str, label: str, minimum: int = 1) -> None:
    while True:
        try:
            value = int(input(f"{label}: ").strip())
            if value < minimum:
                raise ValueError
            config[field] = value
            save_config(config)
            return
        except ValueError:
            print(f"Masukkan angka >= {minimum}.")


def main() -> None:
    config = load_config()

    while True:
        print("\n====================================")
        print(" Distributed Flash Sale - V1 Naive ")
        print("====================================")
        print(f"Worker count : {config['worker_count']}")
        print(f"Product      : {config['product_name']}")
        print(f"Stock        : {config['stock']}")
        print(f"Order count  : {config['order_count']}")
        print("\n[1] Change Count Worker")
        print("[2] Set Barang dan Stok")
        print("[3] Set Jumlah Order Masuk")
        print("[4] Start Simulation")
        print("[5] Show Status")
        print("[6] Stop Workers")
        print("[0] Exit")

        choice = input("\n> ").strip()

        if choice == "1":
            change_int(config, "worker_count", "Jumlah worker", 1)
        elif choice == "2":
            product = input("Nama barang: ").strip()
            if product:
                config["product_name"] = product
            change_int(config, "stock", "Jumlah stok", 1)
            save_config(config)
        elif choice == "3":
            change_int(config, "order_count", "Jumlah order", 1)
        elif choice == "4":
            try:
                run_simulation(config)
            except subprocess.CalledProcessError as exc:
                print(f"Docker command failed with exit code {exc.returncode}.")
            except RedisError as exc:
                print(f"Redis error: {exc}")
        elif choice == "5":
            print(json.dumps(config, indent=2, ensure_ascii=False))
        elif choice == "6":
            try:
                run_compose("stop", "worker")
            except subprocess.CalledProcessError as exc:
                print(f"Docker command failed with exit code {exc.returncode}.")
        elif choice == "0":
            break
        else:
            print("Pilihan tidak dikenal.")


if __name__ == "__main__":
    main()
