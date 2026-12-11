---
name: lceda-migration-gate
description: 立创 EDA 软硬件约束迁移门禁的入口说明。硬件改版（换主控、挪引脚、换晶振）之后，想知道固件还成不成立、怎么跑、边界在哪时使用。读立创 EDA 专业版工程（.eprj3）的板级事实，核对固件的引脚/时钟/CAN 声明与旧板→新板变化，用确定性工具出 PASS / FAIL / PENDING；九个案例可复现。
---

# 立创 EDA 软硬件约束迁移门禁

## 这一段在做什么

读真实立创 EDA 工程里的板级事实（引脚↔网络、主控型号、晶振），用确定性工具核对
型号、来源新鲜度、旧板→新板变化、引脚占用与复用、固件适配（引脚 + 时钟 + CAN）、
时钟树与 CAN 位时序、固件体积，输出 PASS / FAIL / PENDING。

三态语义是本项目的纪律：`PENDING` 与 `FAIL` 在放行上等价，**缺证据不得降级为 PASS**。
模型不参与任何一条计算，只能读工具输出。

## 怎么跑

```powershell
python tools/run_cases.py              # 跑全部案例，结果写进 cases/ACCEPTANCE.md
python tools/verify.py --skip-models   # 单元测试 + 案例验收（不需要任何密钥）
python tools/gate.py --constraints cases/case_b_clock/constraints.json `
                     --old cases/case_b_clock/old_device.json `
                     --device devices/stm32f407vgt6.json
# 带新板事实时才会执行「旧板→新板变化」；没有 --new 时迁移结论恒为 PENDING
python tools/gate.py --constraints cases/case_i_board_change/constraints.json `
                     --old cases/case_i_board_change/old_device.json `
                     --new cases/case_i_board_change/new_board.json `
                     --elf hardware/epoch20/firmware/epoch_main.elf `
                     --device devices/stm32f407vet6.json
```

立创 EDA 工程链路（需要本机客户端 `lceda-pro`）：

```
tools/epru2eprj3.py  →  客户端 open  →  tools/netlist_check.py export
                     →  tools/enet_facts.py --provenance project  →  tools/gate.py
```

新板事实与旧板同一套生成方式：`enet_facts.py <rev2.enet> --out new_board.json --provenance project`
（派生/合成件用 `--provenance synthetic`，报告会标注结论只对合成事实成立）。

字段级细节与实测结论见 `docs/FORMAT-NOTES.md`；做成了什么、还差什么见 `docs/DEVLOG.md`。

## 现在的边界（别当成已完成）

- 两个器件的芯片常数都已按手册逐条核对（F407 16 条、F103 26 条，每条带文档名、表号、页码与原文引文）；但 **F103 的 PLL 结构靠约定映射**（PLLXTPRE/PLLMUL），边界见 README §10 第 2 条。
- 固件侧只认**能抽到的声明**：`.ioc` 的引脚 / `RCC.*` / `CAN1.*`，C 固件的引脚表 / `RCC_PLLCFGR` / `cfgr` 位段。抽不到时钟而约束声明了时钟 → PENDING；固件没声明 CAN → 只作提示。
- 「旧板→新板变化」需要 `old_device.board_pins`（`enet_facts.py` 生成的完整表）与 `--new`；没有新板就恒为 PENDING。**案例 I 的 rev2 是合成件**。
- 中断 / DMA / 外设实例映射**不在判据内**（缺带页码的数据源，见 PLAN §十五 N4-1）。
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
