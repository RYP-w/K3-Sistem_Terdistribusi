"""Fungsi pembantu penyiapan inventory. Setiap shard memiliki sebagian stok total."""

def split_stock(total_stock, shard_count):
    """Membagi stok se-merata mungkin; jumlahnya selalu sama dengan total_stock."""
    total_stock = int(total_stock)
    shard_count = int(shard_count)

    if total_stock < 0:
        raise ValueError("Stock cannot be negative.")
    if shard_count < 1:
        raise ValueError("Shard count must be at least 1.")

    base_stock, extra = divmod(total_stock, shard_count)
    return {
        shard_id: base_stock + (1 if shard_id <= extra else 0)
        for shard_id in range(1, shard_count + 1)
    }


def initialize_inventory(
    redis_client,
    item_name,
    total_stock,
    worker_count,
    request_count,
):
    """Menginisialisasi key Redis proyek ini. Key proyek harus dihapus terlebih dahulu."""
    shard_stock = split_stock(total_stock, worker_count)

    redis_client.set("simulation:item_name", item_name)
    redis_client.set("simulation:initial_stock", int(total_stock))
    redis_client.set("simulation:request_count", int(request_count))
    redis_client.set("simulation:worker_count", int(worker_count))
    redis_client.set("simulation:shard_count", int(worker_count))
    redis_client.set("simulation:next_shard", 0)

    for shard_id, quantity in shard_stock.items():
        redis_client.set(f"inventory:shard:{shard_id}", quantity)

    return shard_stock
