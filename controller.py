"""Pengendali CLI untuk membangun dan menjalankan simulasi flash sale terdistribusi."""

import json
import subprocess
import sys
import time
from pathlib import Path

import requests
import redis
from pymongo import MongoClient

from inventory import initialize_inventory, split_stock
from load_generator import generate_orders

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
MAX_WORKERS = 32


def load_config():
    with CONFIG_PATH.open("r", encoding="utf-8") as file:
        return json.load(file)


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


def wait_for_databases(timeout_seconds=90):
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
            get_local_mongo().admin.command("ping")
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
    deleted = []
    for pattern in patterns:
        batch = []
        for key in redis_client.scan_iter(match=pattern, count=500):
            batch.append(key)
            if len(batch) >= 500:
                redis_client.delete(*batch)
                batch.clear()
        if batch:
            redis_client.delete(*batch)


def initialize_data(config):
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

    mongo_client = get_local_mongo()
    collection = mongo_client["flash_sale"]["order_logs"]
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
            shard_count = int(client.get("simulation:shard_count") or "0")
            last_owner_count = sum(
                1 for shard_id in range(1, shard_count + 1)
                if client.get(f"shard:owner:{shard_id}")
            )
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
    if not wait_for_databases():
        return
    initialize_data(config)
    if start_app_services(config):
        wait_for_app(config)
        print("\nBuild simulasi selesai.")


def get_log_collection():
    return get_local_mongo()["flash_sale"]["order_logs"]


def wait_for_logs(target_count, timeout_seconds=300):
    collection = get_log_collection()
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
    compose(["stop", "gateway", "dispatcher", "worker"], check=False, quiet=True)
    if not wait_for_databases():
        return

    try:
        initialize_data(config)
    except Exception as exc:
        print(f"Gagal menyiapkan data: {exc}")
        print("Pastikan Redis dan MongoDB dari project ini sedang berjalan.")
        return

    if not start_app_services(config):
        return
    wait_for_app(config)

    item_name = config["item"]["name"]
    request_count = int(config["request_count"])
    concurrency = int(config.get("request_concurrency", 100))
    base_url = config.get("gateway_url", "http://localhost:8000")

    print("\nSimulasi dimulai. Semua request memesan tepat 1 item.")
    started_at = time.monotonic()
    load_result = generate_orders(
        base_url=base_url,
        item_name=item_name,
        count=request_count,
        concurrency=concurrency,
    )

    target_logs = load_result["accepted"]
    if target_logs > 0:
        wait_for_logs(target_logs)
    elapsed = max(time.monotonic() - started_at, 0.000001)

    collection = get_log_collection()
    try:
        total_logs = collection.count_documents({})
        successful = collection.count_documents({"status": "success"})
        rejected = collection.count_documents({"status": "rejected"})
    except Exception as exc:
        print(f"Gagal membaca hasil: {exc}")
        return

    print("\n=== Hasil Pemrosesan ===")
    print(f"Order yang dikirim             : {load_result['sent']}")
    print(f"Order diterima Gateway         : {load_result['accepted']}")
    print(f"Log tersimpan di MongoDB       : {total_logs}")
    print(f"Order berhasil diproses worker : {successful}")
    print(f"Order ditolak                  : {rejected}")
    print(f"Waktu simulasi                 : {elapsed:.2f} detik")
    print(f"Throughput                     : {total_logs / elapsed:.2f} order/detik")

    if load_result["failed"]:
        print(
            f"Catatan: {load_result['failed']} order tidak diterima Gateway. "
            "Periksa log container gateway."
        )
    if total_logs != load_result["accepted"]:
        print(
            "Catatan: jumlah log belum sama dengan order yang diterima Gateway. "
            "Periksa log worker/dispatcher dan coba lihat status container."
        )


def show_info(config):
    worker_count = int(config["worker_count"])
    item = config["item"]
    shards = split_stock(item["quantity"], worker_count)
    shard_text = ", ".join(f"'{key}': {value}" for key, value in shards.items())

    print("\n[Info]")
    print(f"Worker = {worker_count}")
    print(f"Shard = {{{shard_text}}}")
    print(f"Item = {{name: '{item['name']}', count: {item['quantity']}}}")
    print(f"Request = {config['request_count']}")
    print("\n[Option]")
    print("1. Ubah Jumlah Worker")
    print("2. Ubah Item")
    print("3. Build Simulasi (hapus container dan data lama)")
    print("4. Mulai Simulasi")
    print("0. Exit")


def change_worker_count(config):
    try:
        value = int(input(f"Jumlah worker baru (1-{MAX_WORKERS}): ").strip())
    except ValueError:
        print("Masukkan angka.")
        return
    if not 1 <= value <= MAX_WORKERS:
        print(f"Jumlah worker harus berada di antara 1 dan {MAX_WORKERS}.")
        return
    config["worker_count"] = value
    save_config(config)
    print(
        f"Worker count disimpan menjadi {value}. "
        "Opsi 3 akan membersihkan dan membangun ulang container; opsi 4 "
        "juga menerapkan konfigurasi saat memulai simulasi."
    )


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
    config = load_config()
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
            elif choice == "0":
                print("Keluar.")
                break
            else:
                print("Pilihan tidak dikenal. Pilih 1, 2, 3, 4, atau 0.")
    except KeyboardInterrupt:
        print("\nController dihentikan. Container tetap berjalan; gunakan Docker Compose untuk menghentikannya.")


if __name__ == "__main__":
    main()
