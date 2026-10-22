"""Fungsi pembantu MongoDB untuk menyimpan satu log akhir per order."""

import os

from pymongo import MongoClient, ASCENDING


def get_mongo_client():
    return MongoClient(
        host=os.getenv("MONGO_HOST", "localhost"),
        port=int(os.getenv("MONGO_PORT", "27017")),
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
    )


def get_logs_collection():
    client = get_mongo_client()
    collection = client[
        os.getenv("MONGO_DATABASE", "flash_sale")
    ][os.getenv("MONGO_COLLECTION", "order_logs")]
    collection.create_index([("order_id", ASCENDING)], unique=True)
    return collection


def clear_logs():
    """Menghapus log untuk proses baru; tidak menghapus database MongoDB lain."""
    collection = get_logs_collection()
    collection.delete_many({})
    return collection
