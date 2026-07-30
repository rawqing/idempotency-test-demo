"""
幂等支付服务（演示用，纯内存实现，无外部依赖）

设计目标：把《幂等测试策略》文档里的"正确实现 vs 反模式"做成可运行、可测的代码。
- 正确实现：用 threading.Lock 把"认领幂等键 → 执行业务 → 标记完成"包成原子操作，
  彻底杜绝 check-then-act（先查后写）竞态 —— 这是 T2 并发测试要保护的东西。
- 反模式（buggy=True）：去掉锁、放大"查"与"写"之间的时间窗，并发下必现双扣。

真实系统里原子性由"数据库事务"提供，这里用一把锁模拟，思想完全一致。
"""


import threading
import time
from dataclasses import dataclass


# ---------- 异常（对应 HTTP 状态码，方便 Flask 层映射） ----------
class ConflictError(Exception):
    """409：请求正在处理中（幂等键处于 PENDING），客户端稍后重试即可。"""


class ParamMismatchError(Exception):
    """400：同一个幂等键，却带了不同参数（不允许用旧钥匙干新活）。"""


@dataclass
class PaymentResult:
    order_no: str
    amount: float
    idem_key: str
    replayed: bool = False  # True = 这是重复请求，返回的是缓存结果


@dataclass
class EmailLog:
    to: str
    subject: str


class PaymentService:
    def __init__(self, buggy: bool = False, ttl: int = 86400):
        self.buggy = buggy        # True 切换为反模式（并发会双扣）
        self.ttl = ttl            # 幂等键保留时长（秒）
        self._lock = threading.Lock()
        self.idem_store: dict = {}   # idem_key -> {status, amount, ts}
        self.payments: list = []     # 真实副作用：扣款记录（T1/T2 断言数它）
        self.emails: list = []       # 真实副作用：邮件（T6 断言数它）
        self._clock: int = 0         # 简化时钟，单位秒（T5 过期用）

    # ---------- 内部：真正执行业务（模拟调用微信支付 + 发邮件） ----------
    def _charge(self, order_no: str, amount: float, idem_key: str) -> PaymentResult:
        # 下面两行代表"对真实世界造成的副作用"——幂等测试盯的就是它们。
        self.payments.append(PaymentResult(order_no, amount, idem_key))
        self.emails.append(EmailLog(to="user@example.com", subject="支付成功"))
        return PaymentResult(order_no, amount, idem_key)

    # ================= 对外：支付（幂等） =================
    def pay(self, idem_key: str, order_no: str, amount: float) -> PaymentResult:
        return self._pay_buggy(idem_key, order_no, amount) if self.buggy \
            else self._pay_correct(idem_key, order_no, amount)

    # ---------- 正确实现：认领 + 执行 + 完成，整段加锁 ----------
    def _pay_correct(self, idem_key, order_no, amount):
        # 第一段锁：原子地"认领"幂等键（唯一约束的等价物）
        with self._lock:
            rec = self.idem_store.get(idem_key)
            if rec is not None:
                if rec["status"] == "COMPLETED":
                    return PaymentResult(order_no, rec["amount"], idem_key, replayed=True)
                # 处于 PENDING（正在处理中）：返回冲突，让客户端稍后重试
                raise ConflictError(f"请求正在处理中: {idem_key}")
            # 认领成功：插入 PENDING
            self.idem_store[idem_key] = {"status": "PENDING", "amount": amount, "ts": self._clock}

        # 释放锁后再做"重操作"（避免长时间持锁影响吞吐）
        result = self._charge(order_no, amount, idem_key)

        # 第二段锁：标记完成（与认领同一把锁，保证不丢状态）
        with self._lock:
            self.idem_store[idem_key] = {
                "status": "COMPLETED", "amount": amount, "ts": self._clock
            }
        return result

    # ---------- 反模式：先查后写，且无锁（并发必双扣） ----------
    def _pay_buggy(self, idem_key, order_no, amount):
        rec = self.idem_store.get(idem_key)
        if rec is not None and rec["status"] == "COMPLETED":
            return PaymentResult(order_no, rec["amount"], idem_key, replayed=True)
        # ⚠️ 没有锁，且故意 sleep 放大"查"与"扣"之间的竞态窗口
        time.sleep(0.01)
        result = self._charge(order_no, amount, idem_key)
        self.idem_store[idem_key] = {"status": "COMPLETED", "amount": amount, "ts": self._clock}
        return result

    # ---------- T4：严格幂等键（同键不同参数必须拒绝） ----------
    def pay_strict_key(self, idem_key, order_no, amount):
        with self._lock:
            rec = self.idem_store.get(idem_key)
            if rec is not None:
                if rec["amount"] != amount or rec["order_no"] != order_no:
                    raise ParamMismatchError("同幂等键不允许不同参数")
                if rec["status"] == "COMPLETED":
                    return PaymentResult(order_no, rec["amount"], idem_key, replayed=True)
        return self._pay_correct(idem_key, order_no, amount)

    # ---------- T5：键过期（超过 TTL 当新请求） ----------
    def pay_with_ttl(self, idem_key, order_no, amount, now=None):
        if now is not None:
            self._clock = now
        with self._lock:
            rec = self.idem_store.get(idem_key)
            if rec is not None:
                if self._clock - rec["ts"] < self.ttl:
                    if rec["status"] == "COMPLETED":
                        return PaymentResult(order_no, rec["amount"], idem_key, replayed=True)
                else:
                    del self.idem_store[idem_key]  # 已过期，删掉当新请求
        return self._pay_correct(idem_key, order_no, amount)

    # ---------- T3 失败注入的"反面教材"：先扣款后记录（非原子） ----------
    def pay_charge_first(self, idem_key, order_no, amount, record: bool = True):
        """反模式：先产生副作用（扣款），再记幂等键。
        record=False 模拟'扣款成功但响应丢失/进程崩溃，没记下 COMPLETED'，
        于是重试时以为没处理过 → 又扣一次（双扣）。"""
        rec = self.idem_store.get(idem_key)
        if rec is not None and rec.get("status") == "COMPLETED":
            return PaymentResult(order_no, rec["amount"], idem_key, replayed=True)
        result = self._charge(order_no, amount, idem_key)  # 副作用先发生
        if record:
            with self._lock:
                self.idem_store[idem_key] = {"status": "COMPLETED", "amount": amount, "ts": self._clock}
        return result

    # ---------- T7：天然幂等（UPSERT，末次写获胜） ----------
    def upsert_order_status(self, order_no, status):
        with self._lock:
            self.idem_store[f"order:{order_no}"] = {"status": status}
        return status

    # ---------- 断言辅助（自动化测试直接数副作用） ----------
    def charge_count(self) -> int:
        return len(self.payments)

    def email_count(self) -> int:
        return len(self.emails)
