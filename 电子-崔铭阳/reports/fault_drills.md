# 网络主备 / 超时重试 / 熔断降级 演练报告

- 生成时间：2026-11-11T20:44:19.727+08:00
- 运行环境：Windows 11 / Python 3.14.6
- 演练方式：本机回环 HTTP 故障注入（真实 socket 超时、连接拒绝、429/401/500、慢响应、抖动）
- 结论：**故障场景 9/9 通过**；熔断恢复演练 **通过**
- 埋点：本次演练写入 41 条 span → `logs/drills_latency.jsonl`（可用 `python -m cmy.cli latency-report` 查看）

> 说明：表中 `max_ms` 是本次演练自定的硬上限（含重试与退避），用于验证「最坏情况下还能不能在预算内收敛」。官方延迟目标是「话音结束→TTS首音」2 秒（见 `configs/latency_budget.json`），D9 专门锁住降级路径不能吃掉全部预算；完整体感延迟仍以浏览器语音链路实测为准。

## 一、故障场景明细

| 编号 | 场景 | 注入故障（主/备） | 期望 | 实际 | 耗时(ms) | 结果 |
|---|---|---|---|---|---|---|
| D1 | 主服务超时 | timeout / ok | degraded=False，走 backup | degraded=False，走 backup | 1772 | PASS |
| D2 | 主服务 429 限流 | http429 / ok | degraded=False，走 backup | degraded=False，走 backup | 234 | PASS |
| D3 | 主服务 401 错 Key | http401 / ok | degraded=False，走 backup | degraded=False，走 backup | 3 | PASS |
| D4 | 完全断网（主备均不可达） | refuse / refuse | degraded=True，兜底 static | degraded=True，兜底 static | 359 | PASS |
| D5 | 主备都返回 500 | http500 / http500 | degraded=True，兜底 static | degraded=True，兜底 static | 363 | PASS |
| D6 | 慢但成功（不应误判降级） | slow / ok | degraded=False，走 primary | degraded=False，走 primary | 616 | PASS |
| D7 | 主服务抖动（先错后好，重试成功） | flaky / ok | degraded=False，走 primary | degraded=False，走 primary | 209 | PASS |
| D8 | 备用也抖动时仍要最终拿到答案 | http500 / flaky | degraded=False，走 backup | degraded=False，走 backup | 419 | PASS |
| D9 | 断网降级：2 秒预算内拿到可播文本 | refuse / refuse | degraded=True，兜底 static | degraded=True，兜底 static | 381 | PASS |

## 二、逐条断言与证据

### D1 主服务超时（PASS）

- 为什么练这个：网络抖动/上游卡住时不能一直等，要有超时并迅速换路。
- 实际走过的路：primary:第3次失败；backup:第1次成功
- 回答开头：（故障演练回答）小兔子把大萝卜分给了森林里的朋友，大家都很开…
- 记录到的错误：primary: [网络] 连接异常：timed out
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=False，实际 False）
  - ✅ 实际走通的线路（期望 backup，实际 backup）
  - ✅ 耗时在演练上限内（1772ms ≤ 3000ms）
  - ✅ 回答文本非空
  - ✅ 正常返回时不弹错误提示

### D2 主服务 429 限流（PASS）

- 为什么练这个：额度被打满时要退避重试并切备用，不能把 429 直接抛给前端。
- 实际走过的路：primary:第3次失败；backup:第1次成功
- 回答开头：（故障演练回答）小兔子把大萝卜分给了森林里的朋友，大家都很开…
- 记录到的错误：primary: [HTTP 429] 上游返回 HTTP 429 {"error": {"message": "rate limit exceeded"}}
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=False，实际 False）
  - ✅ 实际走通的线路（期望 backup，实际 backup）
  - ✅ 耗时在演练上限内（234ms ≤ 3000ms）
  - ✅ 回答文本非空
  - ✅ 正常返回时不弹错误提示

### D3 主服务 401 错 Key（PASS）

- 为什么练这个：配置错误属于不可重试错误，要快速失败并换路，避免无谓等待。
- 实际走过的路：primary:第1次失败；backup:第1次成功
- 回答开头：（故障演练回答）小兔子把大萝卜分给了森林里的朋友，大家都很开…
- 记录到的错误：primary: [HTTP 401] 上游返回 HTTP 401 {"error": {"message": "invalid api key"}}
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=False，实际 False）
  - ✅ 实际走通的线路（期望 backup，实际 backup）
  - ✅ 耗时在演练上限内（3ms ≤ 3000ms）
  - ✅ 回答文本非空
  - ✅ 正常返回时不弹错误提示

### D4 完全断网（主备均不可达）（PASS）

- 为什么练这个：现场断网是最高概率故障，必须降级给兜底内容且页面不白屏。
- 实际走过的路：primary:第3次失败；backup:第3次失败
- 回答开头：模型服务暂时有点忙，先把绘本里的原文说给你听：小兔子在森林里…（提示语：网络有点慢，我先说一句备用的，稍后再试一次。）
- 记录到的错误：primary: [网络] 连接异常：Remote end closed connection without response；backup: [网络] 连接异常：Remote end closed connection without response
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=True，实际 True）
  - ✅ 兜底来源（期望 static，实际 static）
  - ✅ 耗时在演练上限内（359ms ≤ 3000ms）
  - ✅ 回答文本非空
  - ✅ 降级时给出友好提示（不白屏）（网络有点慢，我先说一句备用的，稍后再试一次。）

### D5 主备都返回 500（PASS）

- 为什么练这个：上游服务端崩溃时同样要兜底，并留下可追溯的错误原因。
- 实际走过的路：primary:第3次失败；backup:第3次失败
- 回答开头：模型服务暂时有点忙，先把绘本里的原文说给你听：小兔子在森林里…（提示语：网络有点慢，我先说一句备用的，稍后再试一次。）
- 记录到的错误：primary: [HTTP 500] 上游返回 HTTP 500 {"error": {"message": "internal error"}}；backup: [HTTP 500] 上游返回 HTTP 500 {"error": {"message": "internal error"}}
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=True，实际 True）
  - ✅ 兜底来源（期望 static，实际 static）
  - ✅ 耗时在演练上限内（363ms ≤ 4000ms）
  - ✅ 回答文本非空
  - ✅ 降级时给出友好提示（不白屏）（网络有点慢，我先说一句备用的，稍后再试一次。）

### D6 慢但成功（不应误判降级）（PASS）

- 为什么练这个：宁可慢一点也不轻易降级，避免演示时明明能答却给了兜底话术。
- 实际走过的路：primary:第1次成功
- 回答开头：（故障演练回答）小兔子把大萝卜分给了森林里的朋友，大家都很开…
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=False，实际 False）
  - ✅ 实际走通的线路（期望 primary，实际 primary）
  - ✅ 耗时在演练上限内（616ms ≤ 5000ms）
  - ✅ 回答文本非空
  - ✅ 正常返回时不弹错误提示

### D7 主服务抖动（先错后好，重试成功）（PASS）

- 为什么练这个：偶发 5xx 应被重试吸收，不上报为故障，也不切到备用浪费额度。
- 实际走过的路：primary:第3次成功
- 回答开头：（故障演练回答）小兔子把大萝卜分给了森林里的朋友，大家都很开…
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=False，实际 False）
  - ✅ 实际走通的线路（期望 primary，实际 primary）
  - ✅ 耗时在演练上限内（209ms ≤ 5000ms）
  - ✅ 回答文本非空
  - ✅ 正常返回时不弹错误提示

### D8 备用也抖动时仍要最终拿到答案（PASS）

- 为什么练这个：主挂、备抖的叠加故障，演练最坏组合下的收敛能力。
- 实际走过的路：primary:第3次失败；backup:第3次成功
- 回答开头：（故障演练回答）小兔子把大萝卜分给了森林里的朋友，大家都很开…
- 记录到的错误：primary: [HTTP 500] 上游返回 HTTP 500 {"error": {"message": "internal error"}}
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=False，实际 False）
  - ✅ 实际走通的线路（期望 backup，实际 backup）
  - ✅ 耗时在演练上限内（419ms ≤ 5000ms）
  - ✅ 回答文本非空
  - ✅ 正常返回时不弹错误提示

### D9 断网降级：2 秒预算内拿到可播文本（PASS）

- 为什么练这个：官方口径是「话音结束→TTS首音」2 秒。断网时如果兜底文本都超过 2 秒才出来，后面 TTS 再快也来不及；这一条锁住降级路径的时间预算。
- 实际走过的路：primary:第3次失败；backup:第3次失败
- 回答开头：模型服务暂时有点忙，先把绘本里的原文说给你听：小兔子在森林里…（提示语：网络有点慢，我先说一句备用的，稍后再试一次。）
- 记录到的错误：primary: [网络] 连接异常：Remote end closed connection without response；backup: [网络] 连接异常：Remote end closed connection without response
  - ✅ 不抛异常、返回响应信封
  - ✅ 降级状态符合预期（期望 degraded=True，实际 True）
  - ✅ 兜底来源（期望 static，实际 static）
  - ✅ 耗时在演练上限内（381ms ≤ 2000ms）
  - ✅ 回答文本非空
  - ✅ 降级时给出友好提示（不白屏）（网络有点慢，我先说一句备用的，稍后再试一次。）

## 三、熔断恢复演练

- 状态序列：closed → closed → open → half_open → closed
- 累计拉闸次数：1

- ✅ 两次失败后熔断打开（状态序列 ['closed', 'closed', 'open', 'half_open', 'closed']）
- ✅ 熔断期间直接拒绝新请求
- ✅ 冷却后进入半开试探（状态序列 ['closed', 'closed', 'open', 'half_open', 'closed']）
- ✅ 试探成功即恢复合闸（状态序列 ['closed', 'closed', 'open', 'half_open', 'closed']）
- ✅ 恢复后能正常拿到答案

## 四、对现场演示的意义

1. 断网/上游挂了时，页面显示的是「兜底话术 + 友好提示」，不是白屏或转圈——符合 M5「断网/超时/错 Key 降级不白屏」的要求。
2. 429/401 这类错误不会被无意义地重试三次，会快速切到备用线路，节省现场宝贵时间。
3. 每次切换都带 trace_id 与错误原因，答辩被问「你们怎么保证稳定」时可直接展示本报告。

