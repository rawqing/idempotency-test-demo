"""
幂等测试：覆盖《一文讲透幂等测试怎么做》文章里的 T1–T7 七类用例。

运行（在项目根目录）：
    python -m pytest -v tests/           # 看 PASSED / XFAIL
    python -m pytest -v -s tests/        # 同时打印每个用例的“证据”（推荐）

设计原则（重要）
----------------
所有用例断言的都是**同一份幂等契约**：重复/并发的同键请求，副作用（扣款/邮件）只发生 1 次。
- 正确实现跑这些契约用例 → PASSED（绿），说明契约被满足。
- 反模式 / 有 bug 的实现跑**同一份**契约用例 → 断言失败：
  这里用 @pytest.mark.xfail 标记为“预期失败”。它**不是绿灯 PASS**，
  而是清楚地显示 XFAIL（断言失败 = 用例成功抓到 bug）。
  一旦你把反模式修对，它会变成 XPASS，配合 strict=True 会让构建报错，
  提醒你把这条用例从“预期失败”翻成“正向守护”。

一句话：抓到 bug 的用例应该是“失败”的，绝不能写成“证明 bug 在”的绿灯。
"""
import threading

import pytest

from src.payment_service import (
    PaymentService,
    ParamMismatchError,
    ConflictError,
)


# ============ T1 确定性重复：同键连发两次 ============
def test_T1_deterministic_once():
    svc = PaymentService()
    r1 = svc.pay("k-1", "O1", 100)
    r2 = svc.pay("k-1", "O1", 100)          # 同键同参
    # 契约：第一次扣款成功；第二次不应再扣（被重放）。总扣款 == 1。
    assert r1.replayed is False
    assert r2.replayed is True              # 第二次是重放，未产生新扣款
    assert svc.charge_count() == 1
    print(f"  [T1] 同键两次 → 第1次 replayed={r1.replayed}, 第2次 replayed={r2.replayed}, "
          f"charge_count={svc.charge_count()} ✅ 幂等（只扣1次）")


# ============ T2 并发竞争（正确实现）：同键同时到，只扣 1 次 ============
def test_T2_concurrent_exactly_once_correct():
    svc = PaymentService(buggy=False)
    barrier = threading.Barrier(20)         # 20 个线程同一瞬间释放

    def worker():
        barrier.wait()
        try:
            svc.pay("k-conc", "O1", 100)    # 全部同键
        except ConflictError:
            pass                            # 处于 PENDING 被拒，属正常幂等行为

    ts = [threading.Thread(target=worker) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    # 契约：20 个同键并发，扣款只发生 1 次。
    assert svc.charge_count() == 1
    print(f"  [T2-正确] 20线程并发同键 → charge_count={svc.charge_count()} ✅ "
          f"高并发下仍仅扣1次（其余请求被 ConflictError 拦下）")


# ============ T2 并发（反模式）：同样断言契约，bug 会让它失败 ============
@pytest.mark.xfail(strict=True,
                   reason="反模式并发无锁 → 双扣；此处仍断言 charge_count==1，"
                          "断言必然失败 = 用例成功抓到 bug（显示为 XFAIL，不是绿灯 PASS）")
def test_T2_concurrent_exactly_once_buggy():
    svc = PaymentService(buggy=True)
    barrier = threading.Barrier(20)

    def worker():
        barrier.wait()
        try:
            svc.pay("k-bug", "O1", 100)
        except Exception:
            pass

    ts = [threading.Thread(target=worker) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    print(f"  [T2-反模式] 20线程并发同键 → charge_count={svc.charge_count()} "
          f"（契约要求==1，实际>1=双扣，故本用例 XFAIL：抓到 bug）")
    assert svc.charge_count() == 1          # 契约：并发同键仍只扣 1 次


# ============ T3 失败注入（正确）：响应丢失后重试，不双扣 ============
def test_T3_lost_response_no_double_charge():
    svc = PaymentService()
    r1 = svc.pay("k-3", "O1", 100)          # 成功，但调用方"没收到回执"
    assert r1.replayed is False
    r2 = svc.pay("k-3", "O1", 100)          # 调用方重试（同键）
    # 契约：重试不应再扣。
    assert r2.replayed is True
    assert svc.charge_count() == 1
    print(f"  [T3-正确] 响应丢失后同键重试 → replayed={r2.replayed}, "
          f"charge_count={svc.charge_count()} ✅ 不双扣")


# ============ T3 失败注入（反模式：先扣后记非原子） ============
@pytest.mark.xfail(strict=True,
                   reason="先扣款后记录非原子 → 响应丢失重试会双扣；断言 charge_count==1 "
                          "必然失败 = 抓到 bug（XFAIL，不是绿灯 PASS）")
def test_T3_naive_charge_first_double_charge():
    svc = PaymentService()
    # 反模式方法：扣款成功但"进程崩溃"未记录 COMPLETED
    svc.pay_charge_first("k-3b", "O1", 100, record=False)
    # 调用方重试，以为没处理过 → 又扣一次
    svc.pay_charge_first("k-3b", "O1", 100, record=True)
    print(f"  [T3-反模式] 先扣后记(非原子), 崩溃未记录→重试 → "
          f"charge_count={svc.charge_count()}（契约要求==1，实际2=双扣，故 XFAIL：抓到 bug）")
    # 契约：无论是否崩溃重试，同一笔只应扣 1 次。
    assert svc.charge_count() == 1


# ============ T4 参数不一致：同键改金额应拒绝（400） ============
def test_T4_same_key_diff_param_rejected():
    svc = PaymentService()
    svc.pay_strict_key("k-4", "O1", 100)
    # 契约：同键不同参数必须被拒绝，不允许用旧钥匙干新活。
    with pytest.raises(ParamMismatchError):
        svc.pay_strict_key("k-4", "O1", 200)   # 同键不同金额 → 拒绝
    print("  [T4] 同键改金额 100→200 → 抛出 ParamMismatchError ✅ "
          "拒绝用旧钥匙干新活（对应 HTTP 400）")


# ============ T5 键过期：未过期重放，过期后当新请求 ============
def test_T5_key_expired_treated_as_new():
    svc = PaymentService(ttl=10)
    svc.pay_with_ttl("k-5", "O1", 100, now=0)
    r = svc.pay_with_ttl("k-5", "O1", 100, now=5)        # 未过期 → 重放
    assert r.replayed is True
    assert svc.charge_count() == 1
    r2 = svc.pay_with_ttl("k-5", "O1", 100, now=20)      # 过期 → 当新请求
    # 契约：过期视为新请求，可重新处理（此时总扣款变为 2 次，是合法的“新的一笔”）。
    assert r2.replayed is False
    assert svc.charge_count() == 2
    print(f"  [T5] now=5未过期 replayed={r.replayed}(charge=1); "
          f"now=20过期 replayed={r2.replayed}(charge={svc.charge_count()}) "
          f"✅ 过期后当新请求重新处理")


# ============ T6 副作用守卫：重复触发，邮件只发 1 次 ============
def test_T6_side_effect_guard():
    svc = PaymentService()
    svc.pay("k-6", "O1", 100)
    svc.pay("k-6", "O1", 100)          # 重复
    # 契约：扣款与发邮件等副作用都只发生 1 次。
    assert svc.charge_count() == 1
    assert svc.email_count() == 1
    print(f"  [T6] 重复触发 → charge_count={svc.charge_count()}, "
          f"email_count={svc.email_count()} ✅ 扣款与发邮件等副作用都只发生1次")


# ============ T7 天然幂等：UPSERT 末次写获胜 ============
def test_T7_natural_idempotent_upsert():
    svc = PaymentService()
    svc.upsert_order_status("O1", "paid")
    svc.upsert_order_status("O1", "paid")              # 重复同状态
    assert svc.idem_store["order:O1"]["status"] == "paid"
    svc.upsert_order_status("O1", "shipped")           # 末次写获胜
    # 契约：重复 PUT/DELETE，最终状态一致。
    assert svc.idem_store["order:O1"]["status"] == "shipped"
    print(f"  [T7] UPSERT 末次写获胜 → 最终状态={svc.idem_store['order:O1']['status']} "
          f"✅ 重复 PUT/DELETE 最终状态一致（天然幂等）")
