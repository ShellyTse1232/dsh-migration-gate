---
name: migration-gate
description: 本项目的入口说明。想知道项目现在能做什么、怎么跑、边界在哪时使用。基于立创 EDA 专业版 CLI + .eprj3 的软硬件约束迁移门禁；确定性链路已实现，有 5 个可复现案例。
---

# 迁移门禁

## 这一段在做什么

读真实 EDA 工程里的板级事实（引脚↔网络、主控型号、晶振），用确定性工具核对
型号一致性、时钟树、CAN 位时序、固件体积，输出 PASS / FAIL / PENDING。

三态语义是本项目的纪律：`PENDING` 与 `FAIL` 在放行上等价，**缺证据不得降级为 PASS**。
模型不参与任何一条计算，只能读工具输出。

## 怎么跑

```powershell
python tools/run_cases.py              # 跑全部案例，结果写进 cases/ACCEPTANCE.md
python tools/verify.py --skip-models   # 单元测试 + 案例验收（不需要任何密钥）
python tools/gate.py --constraints cases/case_b_clock/constraints.json `
                     --old cases/case_b_clock/old_device.json `
                     --device devices/stm32f407vgt6.json
```

立创 EDA 工程链路（需要本机客户端 `lceda-pro`）：

```
tools/epru2eprj3.py  →  客户端 open  →  tools/netlist_check.py export
                     →  tools/enet_facts.py  →  tools/gate.py
```

字段级细节与实测结论见 `docs/FORMAT-NOTES.md`；做成了什么、还差什么见 `docs/DEVLOG.md`。

## 现在的边界（别当成已完成）

- F407 的芯片常数已按 DS8626 / RM0090 逐条核对；**F103 的 clock 段仍缺**，相关判据是 PENDING。
- 立创 EDA 读取端**不识别 `up`**（online 模式实测），重建 `.eprj3` 必须用 `--flip-mode off`；
  offline / half-offline 未验证，换模式前要重跑实验。
- KiCad 导入链路保留作样例，不是主路径。

## 动手前先读

1. 仓库根目录 `AGENTS.md`
2. `docs/FORMAT-NOTES.md`（格式实测与复现命令）
3. `docs/DEVLOG.md`（做成了什么、拿什么证明、还差什么）

## 不要做的事

- 不要重写已有的 `fw_size` / `clock_tree` / `can_timing`
- 不要在没有来源的情况下补器件常数：`verified=false` 就只能出 PENDING
- 不要把讨论、方案、与开发无关的内容写进 git
