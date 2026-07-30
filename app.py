"""
HTTP 服务层（Flask）：把 PaymentService 暴露成接口，供 Locust 打并发幂等测试。

运行：
    python app.py                # 正确实现，默认端口 5000
    APP_MODE=buggy python app.py # 反模式，并发下会双扣（用于对比演示）

接口：
    POST /api/pay   头里带 Idempotency-Key，body: {"order_no","amount"}
    GET  /api/stats 返回 {charge_count, email_count, idem_keys}（断言副作用用）
    POST /api/reset 清空状态，方便反复压测
"""
import os

from flask import Flask, request, jsonify

from src.payment_service import (
    PaymentService,
    ParamMismatchError,
    ConflictError,
)


app = Flask(__name__)
# 默认正确实现；设 APP_MODE=buggy 切换为反模式（演示双扣）
BUGGY = os.getenv("APP_MODE", "correct") == "buggy"
service = PaymentService(buggy=BUGGY)


@app.post("/api/pay")
def pay():
    idem_key = request.headers.get("Idempotency-Key")
    if not idem_key:
        return jsonify({"error": "missing Idempotency-Key"}), 400
    body = request.get_json(silent=True) or {}
    order_no = body.get("order_no")
    amount = body.get("amount")
    if order_no is None or amount is None:
        return jsonify({"error": "order_no and amount required"}), 400
    try:
        result = service.pay(idem_key, order_no, amount)
    except ConflictError as e:
        return jsonify({"error": str(e), "replayed": False}), 409
    except ParamMismatchError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({
        "order_no": result.order_no,
        "amount": result.amount,
        "replayed": result.replayed,
    }), 200


@app.get("/api/stats")
def stats():
    return jsonify({
        "charge_count": service.charge_count(),
        "email_count": service.email_count(),
        "idem_keys": len(service.idem_store),
    })


@app.post("/api/reset")
def reset():
    service.__init__(buggy=BUGGY)
    return jsonify({"ok": True})


if __name__ == "__main__":
    # 关掉多线程的 reloader 干扰，用 threaded=True 支撑并发请求
    app.run(host="0.0.0.0", port=5000, threaded=True)
