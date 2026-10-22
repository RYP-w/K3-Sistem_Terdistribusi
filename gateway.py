"""Gateway HTTP: memvalidasi setiap order dan menambahkannya ke Redis Stream masuk."""

from datetime import datetime, timezone

from flask import Flask, jsonify, request
from redis.exceptions import RedisError

from common import get_redis

app = Flask(__name__)
redis_client = get_redis()

ADD_ORDER_SCRIPT = """
if redis.call('EXISTS', KEYS[1]) == 1 then
    return 0
end
redis.call('SET', KEYS[1], 'queued', 'EX', ARGV[1])
redis.call(
    'XADD', KEYS[2], '*',
    'order_id', ARGV[2],
    'item_name', ARGV[3],
    'quantity', ARGV[4],
    'created_at', ARGV[5]
)
return 1
"""


@app.get("/health")
def health():
    try:
        redis_client.ping()
        return jsonify({"status": "ok", "service": "gateway"}), 200
    except RedisError:
        return jsonify({"status": "error", "message": "Redis unavailable"}), 503


@app.post("/orders")
def create_order():
    data = request.get_json(silent=True) or {}
    order_id = str(data.get("order_id", "")).strip()
    item_name = str(data.get("item_name", "")).strip()
    quantity = data.get("quantity")

    if not order_id:
        return jsonify({"accepted": False, "error": "order_id is required"}), 400

    if not item_name:
        return jsonify({"accepted": False, "error": "item_name is required"}), 400

    # Proyek awal ini memodelkan satu item untuk setiap order.
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity != 1:
        return jsonify({
            "accepted": False,
            "error": "quantity must be exactly 1 for this simulation",
        }), 400

    try:
        current_item = redis_client.get("simulation:item_name")
        if current_item is None:
            return jsonify({
                "accepted": False,
                "error": "simulation is not initialized; run the controller first",
            }), 503

        if item_name != current_item:
            return jsonify({
                "accepted": False,
                "error": f"unknown item; current item is {current_item}",
            }), 400

        created_at = datetime.now(timezone.utc).isoformat()
        added = redis_client.eval(
            ADD_ORDER_SCRIPT,
            2,
            f"idempotency:{order_id}",
            "orders:incoming",
            604800,
            order_id,
            item_name,
            quantity,
            created_at,
        )
        # ID duplikat dihitung sebagai diterima, tetapi tidak dimasukkan dua kali.
        return jsonify({
            "accepted": True,
            "duplicate": added == 0,
            "order_id": order_id,
        }), 202
    except RedisError:
        app.logger.exception("Could not add order to Redis")
        return jsonify({"accepted": False, "error": "Redis unavailable"}), 503


if __name__ == "__main__":
    port = int(__import__("os").getenv("GATEWAY_PORT", "8000"))
    app.run(host="0.0.0.0", port=port, threaded=True)
