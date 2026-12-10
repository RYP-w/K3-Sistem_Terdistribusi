"""Pengendali CLI untuk membangun dan menjalankan simulasi flash sale terdistribusi."""

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import requests
import redis
from pymongo import MongoClient

from inventory import initialize_inventory, split_stock
from load_generator import generate_orders
from simulation_metrics import ContainerMonitor

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
ALLOWED_WORKER_COUNTS = (1, 2, 4, 8)
WORKER_CHOICES = ", ".join(map(str, ALLOWED_WORKER_COUNTS))


def load_config():
    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        config = json.load(file)
    count = config.get("worker_count")
    if type(count) is not int or count not in ALLOWED_WORKER_COUNTS:
        raise ValueError(f"worker_count di config.json harus salah satu dari {WORKER_CHOICES}.")
    return config


def save_config(config):
    with CONFIG_PATH.open("w", encoding="utf-8") as file:
        json.dump(config, file, ensure_ascii=False, indent=2)
        file.write("\n")


def compose(args, check=True, quiet=False):
    command = ["docker", "compose", *args]
    if not quiet:
        print("\n$", " ".join(command), flush=True)
    try:
        result = subprocess.run(
            command,
            cwd=BASE_DIR,
            text=True,
            check=False,
            capture_output=quiet,
        )
    except FileNotFoundError:
        print("Docker CLI tidak ditemukan. Pastikan Docker terpasang dan ada di PATH.")
        return False

    if result.returncode != 0:
        if quiet:
            message = (result.stderr or result.stdout or "").strip()
            if message and not check:
                print(message)
        else:
            print(f"Perintah gagal dengan kode {result.returncode}.")
        if check:
            if not quiet:
                print("Periksa pesan Docker di atas dan panduan README untuk OS Anda.")
            return False
    return result.returncode == 0


def get_local_redis():
    return redis.Redis(
        host="localhost",
        port=6379,
        decode_responses=True,
        socket_connect_timeout=3,
        socket_timeout=5,
    )


def get_local_mongo():
    return MongoClient(
        host="localhost",
        port=27017,
        serverSelectionTimeoutMS=2500,
        connectTimeoutMS=2500,
    )


def wait_for_databases(mongo_client, timeout_seconds=90):
    print("Menunggu Redis dan MongoDB siap...", flush=True)
    end_time = time.monotonic() + timeout_seconds
    last_error = ""
    while time.monotonic() < end_time:
        redis_ok = False
        mongo_ok = False
        try:
            redis_ok = bool(get_local_redis().ping())
        except Exception as exc:
            last_error = str(exc)
        try:
            mongo_client.admin.command("ping")
            mongo_ok = True
        except Exception as exc:
            last_error = str(exc)
        if redis_ok and mongo_ok:
            return True
        time.sleep(1)

    print(f"Database belum siap: {last_error}")
    return False


def clear_project_keys(redis_client):
    """Hanya menghapus key milik proyek ini, bukan semua key di Redis."""
    patterns = [
        "simulation:*",
        "inventory:shard:*",
        "orders:*",
        "order:result:*",
        "idempotency:*",
        "dispatch:route:*",
        "shard:owner:*",
    ]
    for pattern in patterns:
        batch = []
        for key in redis_client.scan_iter(match=pattern, count=500):
            batch.append(key)
            if len(batch) >= 500:
                redis_client.delete(*batch)
                batch.clear()
        if batch:
            redis_client.delete(*batch)


def initialize_data(config, collection):
    redis_client = get_local_redis()
    clear_project_keys(redis_client)

    item = config["item"]
    shard_stock = initialize_inventory(
        redis_client=redis_client,
        item_name=item["name"],
        total_stock=item["quantity"],
        worker_count=config["worker_count"],
        request_count=config["request_count"],
    )

    collection.delete_many({})
    collection.create_index("order_id", unique=True)

    print(f"Data awal dibuat. Pembagian stok shard: {shard_stock}")
    return shard_stock


def wait_for_app(config, timeout_seconds=60):
    base_url = config.get("gateway_url", "http://localhost:8000").rstrip("/")
    end_time = time.monotonic() + timeout_seconds
    last_owner_count = 0

    while time.monotonic() < end_time:
        gateway_ok = False
        try:
            response = requests.get(f"{base_url}/health", timeout=2)
            gateway_ok = response.status_code == 200
        except requests.RequestException:
            pass

        try:
            client = get_local_redis()
            raw_count = client.get("simulation:shard_count")
            shard_count = int(raw_count) if isinstance(raw_count, str) else 0
            keys = [f"shard:owner:{i}" for i in range(1, shard_count + 1)]
            owners = client.mget(keys) if keys else []
            last_owner_count = len({owner for owner in owners if owner}) if isinstance(owners, list) else 0
        except Exception:
            last_owner_count = 0

        if gateway_ok and last_owner_count >= config["worker_count"]:
            print("Gateway siap dan semua shard sudah memiliki worker.")
            return True
        time.sleep(1)

    print(
        "Peringatan: Gateway atau semua worker belum siap "
        f"(worker yang memiliki shard: {last_owner_count}/{config['worker_count']})."
    )
    return False


def start_app_services(config):
    worker_count = int(config["worker_count"])
    return compose([
        "up", "-d", "--build",
        "--scale", f"worker={worker_count}",
        "gateway", "dispatcher", "worker",
    ])


def rebuild_simulation(config):
    print("\nPERINGATAN: semua container project dan volume Redis/MongoDB akan dihapus.")
    print("Log simulasi dan data inventory saat ini akan hilang.")
    answer = input("Ketik 'y' untuk melanjutkan: ").strip().lower()
    if answer != "y":
        print("Build dibatalkan.")
        return

    if not compose(["down", "--volumes", "--remove-orphans"]):
        return
    if not compose(["build"]):
        return
    if not compose(["up", "-d", "redis", "mongodb"]):
        return
    with get_local_mongo() as mongo_client:
        if not wait_for_databases(mongo_client):
            return
        initialize_data(config, mongo_client["flash_sale"]["order_logs"])
    if start_app_services(config) and wait_for_app(config):
        print("\nBuild simulasi selesai.")


def wait_for_logs(collection, target_count, timeout_seconds=300):
    end_time = time.monotonic() + timeout_seconds
    last_count = -1

    while time.monotonic() < end_time:
        try:
            current_count = collection.count_documents({})
        except Exception as exc:
            print(f"\nTidak bisa membaca log MongoDB: {exc}")
            return None

        if current_count != last_count:
            print(
                f"\rLog tersimpan di MongoDB: {current_count:,}/{target_count:,}",
                end="\n" if current_count >= target_count else "",
                flush=True,
            )
            last_count = current_count

        if current_count >= target_count:
            return current_count
        time.sleep(1)

    print("\nWaktu tunggu habis; hasil yang sudah tersimpan tetap akan ditampilkan.")
    return last_count if last_count >= 0 else None


def start_simulation(config):
    print("\nMenyiapkan service...")
    if not compose(["up", "-d", "redis", "mongodb"]):
        return

    # Hentikan service komputasi sebelum mengatur ulang antrean/inventory
    # untuk menghindari konflik dengan worker.
    if not compose(["stop", "gateway", "dispatcher", "worker"], check=False, quiet=True):
        return
    with get_local_mongo() as mongo_client:
        if not wait_for_databases(mongo_client):
            return
        collection = mongo_client["flash_sale"]["order_logs"]
        try:
            initialize_data(config, collection)
        except Exception as exc:
            print(f"Gagal menyiapkan data: {exc}")
            print("Pastikan Redis dan MongoDB dari project ini sedang berjalan.")
            return

        if start_app_services(config) and wait_for_app(config):
            run_orders(config, collection)


def run_orders(config, collection):
    item_name = config["item"]["name"]
    request_count = int(config["request_count"])
    concurrency = int(config.get("request_concurrency", 100))
    base_url = config.get("gateway_url", "http://localhost:8000")

    print("\nSimulasi dimulai. Semua request memesan tepat 1 item.")
    started_utc = datetime.now(timezone.utc)
    with ContainerMonitor(BASE_DIR, int(config["worker_count"])) as monitor:
        started_at = time.monotonic()
        load = generate_orders(base_url, item_name, request_count, concurrency)
        send_seconds = time.monotonic() - started_at
        observed = wait_for_logs(collection, load["accepted"]) if load["accepted"] else 0
        elapsed = time.monotonic() - started_at

    try:
        workers = list(collection.aggregate([
            {"$group": {
                "_id": "$worker_id",
                "shards": {"$addToSet": "$shard_id"},
                "orders": {"$sum": 1},
                "successful": {"$sum": {"$cond": [{"$eq": ["$status", "success"]}, 1, 0]}},
                "rejected": {"$sum": {"$cond": [{"$eq": ["$status", "rejected"]}, 1, 0]}},
            }},
            {"$sort": {"_id": 1}},
        ]))
    except Exception as exc:
        print(f"Gagal membaca hasil MongoDB: {exc}")
        return

    for number, worker in enumerate(workers, start=1):
        worker["name"] = f"Worker {number}"

    total = sum(w["orders"] for w in workers)
    successful = sum(w["successful"] for w in workers)
    rejected = sum(w["rejected"] for w in workers)
    complete = observed == total == load["accepted"] == load["sent"] and successful + rejected == total
    report = {
        "started_at": started_utc.isoformat(), "config": config,
        "status": "lengkap" if complete else "parsial", "load": load,
        "logged": total, "successful": successful, "rejected": rejected,
        "send_seconds": send_seconds, "elapsed_seconds": elapsed,
        "observed_logs": observed,
        "throughput_orders_s": observed / elapsed if observed is not None and elapsed > 0 else None,
        "resources": monitor.summary(), "workers": workers,
    }
    show_result(report)
    save_result(report)


def section(title):
    heading = title
    if sys.stdout.isatty() and "NO_COLOR" not in os.environ and os.getenv("TERM") != "dumb":
        heading = f"\033[1;36m{title}\033[0m"
    print(f"\n{heading}\n{'-' * len(title)}")


def metric(label, value):
    print(f"  {label:<29}  {value}")


def show_result(report):
    load = report["load"]
    config = report["config"]
    section(f"Hasil simulasi | {config['worker_count']} worker")
    metric("Item / stok awal", f"{config['item']['name']} / {config['item']['quantity']}")
    metric("Order dikirim", load["sent"])
    metric("Dikonfirmasi Gateway", load["accepted"])
    metric("Gagal dikonfirmasi", load["failed"])
    metric("Log akhir MongoDB", report["logged"])
    metric("Pembelian berhasil", report["successful"])
    metric("Pembelian ditolak", report["rejected"])

    section("Kinerja simulasi")
    metric("Durasi pengiriman", f"{report['send_seconds']:.2f} detik")
    metric("Durasi end-to-end", f"{report['elapsed_seconds']:.2f} detik")
    throughput = report["throughput_orders_s"]
    metric("Throughput order selesai", f"{throughput:.2f} order/detik" if throughput is not None else "N/A")
    resources = report["resources"]
    section("Sumber daya container proyek")
    metric("Jumlah sampel Docker", resources["samples"])
    for label, key, unit in [
        ("CPU rata-rata", "cpu_mean_pct", "%"),
        ("CPU puncak", "cpu_peak_pct", "%"),
        ("RAM puncak", "memory_peak_mib", " MiB"),
    ]:
        value = resources[key]
        metric(label, f"{value:.2f}{unit}" if value is not None else "N/A")
    if resources["samples"]:
        print("  CPU 100% setara dengan satu inti logis.")
    if resources["note"]:
        print(f"  Catatan pengukuran: {resources['note']}")

    section("Pembagian order per worker")
    workers = report["workers"]
    metric("Worker dengan log / target", f"{len(workers)} / {report['config']['worker_count']}")
    if workers:
        print(f"  {'ID Worker':<14} {'Nama':<10} {'Order':>8} {'Sukses':>8} {'Ditolak':>8}   Shard")
    for worker in workers:
        shards = ", ".join(str(i) for i in sorted(worker["shards"]))
        print(f"  {worker['_id']:<14} {worker['name']:<10} {worker['orders']:>8} {worker['successful']:>8} "
              f"{worker['rejected']:>8}   {shards}")


def save_result(report):
    directory = BASE_DIR / "results"
    path = directory / f"simulasi-{uuid4().hex}.json"
    temporary = path.with_suffix(".tmp")
    try:
        directory.mkdir(exist_ok=True)
        temporary.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        temporary.replace(path)
        print(f"\nRingkasan tersimpan di {path.relative_to(BASE_DIR)}")
    except OSError as exc:
        print(f"Ringkasan gagal disimpan: {exc}")


def remove_containers():
    section("Hapus semua container proyek")
    print("  Docker akan menghentikan dan menghapus container proyek ini.")
    print("  Volume Redis dan MongoDB tetap tersimpan.")
    if input("Lanjutkan? [y/N] ").strip().lower() != "y":
        print("Penghapusan dibatalkan.")
        return
    if compose(["down", "--remove-orphans"]):
        print("Container proyek telah dihapus.")


def show_worker_choices(selected):
    choices = "   ".join(
        f"[{count}]" if count == selected else str(count)
        for count in ALLOWED_WORKER_COUNTS
    )
    metric("Worker ([ ] = terpilih)", choices)


def show_info(config):
    worker_count = int(config["worker_count"])
    item = config["item"]
    stocks = split_stock(item["quantity"], worker_count)
    section("Flash sale | Controller simulasi")
    metric("Item", item["name"])
    metric("Stok awal", item["quantity"])
    show_worker_choices(worker_count)
    metric("Jumlah shard", len(stocks))
    sizes = sorted(set(stocks.values()))
    metric("Stok awal per shard", " atau ".join(map(str, sizes)))
    metric("Order / konkurensi diminta", f"{config['request_count']} / {config.get('request_concurrency', 100)}")
    section("Menu")
    print("  1  Ubah jumlah worker")
    print("  2  Ubah item, stok, dan jumlah order")
    print("  3  Bangun ulang dan hapus data lama")
    print(f"  4  Mulai simulasi dengan {worker_count} worker")
    print("  5  Hapus semua container proyek")
    print("  0  Keluar")


def change_worker_count(config):
    section("Ubah jumlah worker")
    show_worker_choices(config["worker_count"])
    entry = input("Ketik jumlah worker (Enter untuk kembali): ").strip()
    if not entry:
        return
    try:
        value = int(entry)
    except ValueError:
        print(f"Pilih salah satu jumlah worker: {WORKER_CHOICES}.")
        return
    if value not in ALLOWED_WORKER_COUNTS:
        print(f"Pilih salah satu jumlah worker: {WORKER_CHOICES}.")
        return
    config["worker_count"] = value
    save_config(config)
    print(f"Simulasi berikutnya akan menggunakan {value} worker.")


def change_item(config):
    name = input("Nama item: ").strip()
    if not name:
        print("Nama item tidak boleh kosong.")
        return
    try:
        quantity = int(input("Jumlah stok awal (>= 0): ").strip())
        request_count = int(input("Jumlah order yang dikirim: ").strip())
    except ValueError:
        print("Stok dan jumlah order harus berupa angka bulat.")
        return

    if quantity < 0 or request_count < 0:
        print("Stok dan jumlah order tidak boleh negatif.")
        return

    config["item"] = {"name": name, "quantity": quantity}
    config["request_count"] = request_count
    save_config(config)
    print("Konfigurasi item disimpan. Opsi 4 akan menerapkannya pada simulasi berikutnya.")


def main():
    try:
        config = load_config()
    except ValueError as exc:
        sys.exit(f"Konfigurasi tidak valid: {exc}")
    try:
        while True:
            show_info(config)
            choice = input("> ").strip()

            if choice == "1":
                change_worker_count(config)
            elif choice == "2":
                change_item(config)
            elif choice == "3":
                rebuild_simulation(config)
            elif choice == "4":
                start_simulation(config)
            elif choice == "5":
                remove_containers()
            elif choice == "0":
                print("Keluar.")
                break
            else:
                print("Pilihan tidak dikenal. Pilih 1, 2, 3, 4, 5, atau 0.")
    except KeyboardInterrupt:
        print("\nController dihentikan. Container tetap berjalan; gunakan Docker Compose untuk menghentikannya.")


if __name__ == "__main__":
    main()
