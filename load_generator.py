"""Pembuat beban: mengirim jumlah order satu item yang dapat diatur ke Gateway."""

import argparse
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import requests

_thread_state = threading.local()


def get_session():
    """Menggunakan satu sesi HTTP keep-alive untuk setiap thread."""
    if not hasattr(_thread_state, "session"):
        _thread_state.session = requests.Session()
    return _thread_state.session


def send_one(base_url, item_name, number, max_retries=4):
    order_id = f"ORD-{number:06d}-{uuid.uuid4().hex[:10]}"
    payload = {
        "order_id": order_id,
        "item_name": item_name,
        "quantity": 1,
    }

    session = get_session()
    last_error = "Tidak ada percobaan pengiriman."
    for attempt in range(max_retries):
        try:
            response = session.post(
                f"{base_url.rstrip('/')}/orders",
                json=payload,
                timeout=15,
            )
            if response.status_code in (200, 202):
                body = response.json()
                if body.get("accepted"):
                    return True, None
                return False, f"HTTP {response.status_code}: order tidak dikonfirmasi"
            last_error = f"HTTP {response.status_code}: {response.text[:200]}"
            if 400 <= response.status_code < 500:
                return False, last_error
        except requests.RequestException as exc:
            last_error = f"{type(exc).__name__}: {exc}"

        if attempt < max_retries - 1:
            time.sleep(0.1 * 2 ** attempt)

    return False, f"{order_id}: gagal setelah {max_retries} percobaan. {last_error}"


def generate_orders(base_url, item_name, count, concurrency=100):
    """Mengirim order secara bersamaan dan mengembalikan jumlah yang diterima Gateway."""
    if count < 0:
        raise ValueError("Request count cannot be negative.")
    concurrency = max(1, min(int(concurrency), max(1, count)))

    accepted = 0
    failed = 0

    print(f"Mengirim {count:,} order ke Gateway...", flush=True)
    if count == 0:
        return {"sent": 0, "accepted": 0, "failed": 0}

    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        results = executor.map(
            lambda number: send_one(base_url, item_name, number),
            range(1, count + 1),
        )
        for done, (ok, error) in enumerate(results, start=1):
            if ok:
                accepted += 1
            else:
                failed += 1
                if failed <= 5:
                    print(f"\n[Load Generator] Order gagal: {error}", flush=True)

            if done % 1000 == 0 or done == count:
                print(
                    f"\rTerkirim: {done:,}/{count:,} | "
                    f"Gateway menerima: {accepted:,} | Gagal: {failed:,}",
                    end="\n" if done == count else "",
                    flush=True,
                )

    return {"sent": count, "accepted": accepted, "failed": failed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--item", default="Tas")
    parser.add_argument("--count", type=int, default=20000)
    parser.add_argument("--concurrency", type=int, default=100)
    args = parser.parse_args()

    result = generate_orders(args.url, args.item, args.count, args.concurrency)
    print(result)


if __name__ == "__main__":
    main()
