"""
Locust 并发幂等压测脚本（对应文档第 8 节"能不能用工具自动化"）。

它模拟 N 个"同一笔支付的不同重试"——所有请求用同一个 Idempotency-Key 同时打到服务。
正确实现下，无论多少并发，charge_count 都应 == 1；反模式（APP_MODE=buggy）下会 >1。

用法：
    # 1) 先起服务
    python app.py
    # 2) 起 Locust（无界面，跑 15 秒，100 个并发用户，瞬时生成）
    locust -f locustfile.py --users 100 --spawn-rate 100 --run-time 15s \
           --headless -H http://localhost:5000
    # 3) 另开终端看副作用是否只发生 1 次
    curl http://localhost:5000/api/stats
"""
from locust import HttpUser, task, between


class IdempotencyUser(HttpUser):
    wait_time = between(0, 0)   # 尽量同时发出，制造并发

    @task
    def pay(self):
        # 全部用同一个 Idempotency-Key → 模拟"同一笔的 100 次并发重试"
        self.client.post(
            "/api/pay",
            json={"order_no": "ORD-001", "amount": 100},
            headers={"Idempotency-Key": "same-key-123"},
            name="pay_idempotent",
        )
