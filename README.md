# 幂等测试演示工程（教学 Demo）

把配套文章《一文讲透幂等测试怎么做》里“幂等测试怎么落地”的部分，做成一个**能直接跑、能直接抓 bug**的最小工程。

> ⚠️ **这个工程的定位（先读这段）**
> 它**不是**一个生产级支付服务，而是一个**用来演示“幂等测试怎么做”**的教学工程。它的价值不在于“把幂等做对”，而在于：
> 1. 同时给出**正确实现**与**反模式（buggy）**两个版本，让你直观对比同样的接口在两种写法下的副作用差异；
> 2. 让测试用例既能**证明**“正确实现确实幂等”，也能**抓出**反模式埋下的双扣 / 重复发邮件等问题；
> 3. 其中“反模式用例”（如 `test_T2_concurrent_exactly_once_buggy`）跑的是**和正确实现同一份幂等契约**（断言 `charge_count == 1`）。因为反模式确实双扣，这条断言会**失败**——显示为 `XFAIL`（预期失败），意味着“测试成功抓到 bug”。它**绝不是绿灯 PASS**：绿灯反而说明用例没抓到任何东西。
>
> **抓到 bug 的用例应该是“失败”的，不能是 pass。** 测试断言的是“正确的契约”，不是“bug 存在”。demo 必须**故意保留问题**，测试才有意义——这正是本工程与“把代码写对就完事”的工程最大的区别。

---

## 1. 目录结构

```
idempotency-test-demo/
├── app.py                 # Flask HTTP 服务（暴露 /api/pay 等，正确/反模式可切换）
├── locustfile.py          # Locust 并发幂等压测脚本（模拟“同一笔的 N 次并发重试”）
├── requirements.txt
├── src/
│   ├── __init__.py
│   └── payment_service.py # 被测对象：支付服务（正确实现 + 若干反模式）
└── tests/
    ├── __init__.py
    └── test_idempotency.py # pytest 覆盖 T1–T7，含正向断言与负向“抓 bug”断言
```

---

## 2. 环境准备

```bash
# 用任意 Python 3.10+，建议开个虚拟环境
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

> `pytest` 与 `flask` 是跑测试 / HTTP 层必需的；`locust` 仅第 4 节并发压测需要，可单独装。

---

## 3. 跑自动化测试（T1–T7，共 9 个用例）

```bash
# 必须在项目根目录执行，保证能 import src
python -m pytest -v tests/
```

预期：**7 passed, 2 xfailed**。

- **7 passed（绿）**：在正确实现上跑这份幂等契约，全部满足。
- **2 xfailed（预期失败，不是绿灯）**：在反模式上跑**同一份**契约。断言 `charge_count == 1` 必然失败 —— 它显示为 `XFAIL`，意思是“断言失败 = 用例成功抓到 bug”。**它绝不是绿灯 PASS**，绿灯反而说明用例没抓到任何东西。

> 设计铁律：**测试断言的是“正确的契约”，不是“bug 存在”**。
> 以支付为例：同参数连发两次，契约是“第一次扣款成功、第二次不应再扣”。所以第二次请求的断言就是“总扣款仍为 1”；如果第二次真的又扣了（命中 bug），这条断言就**失败** —— 失败才说明用例抓到了 bug。
> 之前若写成 `assert charge_count > 1` 去“证明 bug 在”，用例会绿灯通过，等于把 bug 藏在了绿灯里，这恰恰是错的。

### 用例分两类，请看清区别

| 类型 | 用例 | 断言的契约 | 结果含义 |
| --- | --- | --- | --- |
| **正向**（正确实现满足契约） | `test_T1`/`T2_correct`/`T3_lost_response`/`T4`/`T5`/`T6`/`T7` | 重复/并发/过期/重放后副作用仍为 1 | PASSED ✅ 实现确实幂等 |
| **反模式**（违反契约被抓） | `test_T2_concurrent_exactly_once_buggy` | 同样断言 `charge_count == 1` | XFAIL 🐞 并发双扣，断言失败 = 抓到 bug（非 PASS） |
| **反模式**（违反契约被抓） | `test_T3_naive_charge_first_double_charge` | 同样断言 `charge_count == 1` | XFAIL 🐞 先扣后记非原子双扣，断言失败 = 抓到 bug（非 PASS） |

> 这两个 `xfail` 用 `strict=True` 标注：一旦你把反模式修对，它们会变成 `XPASS` 并让构建报错，提醒你把断言从“预期失败”翻成“正向守护”（`== 1` 变绿）。这是“bug 修掉 → 测试转为回归守护”的标准做法。
> 若你想看刺眼的红色 `FAILED` 而非 `XFAIL`，去掉这两处 `@pytest.mark.xfail` 即可——它们会立刻变红，同样说明“抓到了 bug”。

---

## 4. 跑 Locust 并发压测（对应文章“六、能不能用工具自动化”）

```bash
# 终端 A：起服务（正确实现，并发下 charge_count 应为 1）
python app.py

# 终端 B：无界面跑 100 并发、15 秒
locust -f locustfile.py --users 100 --spawn-rate 100 --run-time 15s \
       --headless -H http://localhost:5000

# 终端 C：看副作用到底发生几次
curl http://localhost:5000/api/stats
# 正确实现 → {"charge_count": 1, ...}
```

想看“双扣”长啥样，把服务切成反模式再跑一遍：

```bash
APP_MODE=buggy python app.py
# 同样 Locust 打完后 curl /api/stats → charge_count 会远大于 1
```

> 注意：反模式的双扣**只在并发下出现**。顺序重复请求时反模式仍会检查 `COMPLETED` 并重放，所以顺序调用 `charge_count` 仍是 1；只有 100 个线程同一瞬间打到同一个 `Idempotency-Key` 时，`sleep(0.01)` 放大的查-写窗口才会让多个请求同时越过检查、各扣一次。这正是 Locust / pytest 并发用例要暴露的问题。

---

## 5. 用例 ↔ 文章对照表

| 文章用例 | 本工程对应 | 验证点 |
|---------|-----------|-------|
| T1 确定性重复 | `test_T1_deterministic_once` | 同键两次，charge_count==1 |
| T2 并发竞争（正确） | `test_T2_concurrent_exactly_once_correct` | 20 并发同键，charge_count==1 |
| T2 并发（反例 / 抓 bug） | `test_T2_concurrent_exactly_once_buggy` | 反模式并发，断言 charge_count==1 失败 → XFAIL（抓到双扣） |
| T3 失败注入（正确） | `test_T3_lost_response_no_double_charge` | 响应丢失重试，不双扣 |
| T3 失败注入（反例 / 抓 bug） | `test_T3_naive_charge_first_double_charge` | 先扣后记非原子，断言 charge_count==1 失败 → XFAIL（抓到双扣） |
| T4 参数不一致 | `test_T4_same_key_diff_param_rejected` | 同键改金额 → 400 |
| T5 键过期 | `test_T5_key_expired_treated_as_new` | 过期后当新请求 |
| T6 副作用守卫 | `test_T6_side_effect_guard` | 重复触发，邮件只 1 封 |
| T7 天然幂等 | `test_T7_natural_idempotent_upsert` | UPSERT 末次写获胜 |

---

## 6. 反模式清单（demo 刻意埋的雷，供用例去抓）

`src/payment_service.py` 里除 `_pay_correct` 外，都是“会出事”的写法，专门用来演示测试方法论如何发现它们：

- **`_pay_buggy`（并发双扣）**：去掉锁，并在“查”与“扣”之间 `sleep` 放大竞态窗口。并发同键请求会同时越过 `COMPLETED` 检查，各自扣一次——T2 反例抓它。
- **`pay_charge_first`（先扣后记，非原子）**：副作用（扣款）先于幂等键记录发生；若扣款后进程崩溃/响应丢失未记录，重试会以为没处理过再扣一次——T3 反例抓它。
- **`pay_strict_key`（T4 参数守卫）**：正确实现的范本——同键不同参数必须拒绝，否则旧钥匙能被拿去干新活。
- **`pay_with_ttl`（T5 过期）**：超过 TTL 视为新请求，避免“永久缓存导致永远重放旧结果”。

---

## 7. 落地提示（来自文章“六、能不能用工具自动化”利弊分析）

- **自动化擅长**：T1/T2/T3/T4/T6 + CI 回归，尤其 T2 并发——人点不出来，脚本 100 线程轻松覆盖。
- **自动化局限**：真实竞态会 flaky（时过时不过），本 demo 用 `barrier + sleep` 放大窗口让竞态稳定复现；生产环境建议配合“确定性插桩”或 Chaos 工具（Toxiproxy / Chaos Mesh）。
- **前提条件**：自动化绕不开“查副作用”，所以脚本/服务要能访问数据库或余额接口（本 demo 用内存 `charge_count()` 直接数）。
- **别全信自动化**：覆盖的是“已知会重复的入口”，探索性发现新重复入口、业务语义核对仍需人工。

---

## 8. 已知盲区（demo 暂未写用例覆盖，待补充）

作为教学工程，下面这个真实缺陷目前**没有任何用例去抓**，列出来供你练习“如何为它写测试”：

- **PENDING 卡死**：`_pay_correct` 在“认领 PENDING → 扣款 → 标记 COMPLETED”之间释放了锁。若进程在**扣款成功后、标记 COMPLETED 前崩溃**，幂等键会永久卡在 `PENDING`，后续同键重试一律拿 `ConflictError` 且永不重新处理（既不再双扣，也永远不成功）。真实系统通常需给 `PENDING` 加 TTL / 超时恢复机制。欢迎补一个“崩溃后重试应成功”的负向/正向用例。

配套文章：《一文讲透幂等测试怎么做》（`_posts/test-methodology/2026-07-23-idempotency-test-howto.md`）——其中「五、实践案例」给出等价代码片段，「六、能不能用工具自动化」对应本工程的 Locust / pytest 落地。
