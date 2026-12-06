---
name: migration-gate
description: 硬件改版迁移门禁。当用户要核验「换主控/挪引脚/改时钟」后固件是否仍然成立，或要跑门禁、看 PASS/FAIL/PENDING 判定、补迁移证据时使用。只做判定，不改工程。
---

# 迁移门禁怎么跑

这个仓库做一件事：**把"硬件改了，固件还成立吗"变成一个可被机器判定的问题。**

四道判据，全部是确定性工具算的，模型只负责解释和写报告：

| 判据 | 工具 | 失败意味着 |
| --- | --- | --- |
| 型号一致性 | `tools/gate.py` 第一段 | 数据源还停在旧芯片，后面全白算 |
| 时钟与 CAN 位时序 | `tools/clock_tree.py` | PLL/总线超限，或位时序无法整数分频 |
| 固件体积 | `tools/fw_size.py` | Flash/RAM 超预算 |
| 器件常数是否核实 | `devices/*.json` 的 `source.verified` | 数值算得出但不担保，只能 PENDING |

## 什么时候直接用，什么时候别用

- 用户给了约束文件 + 旧硬件描述 +（可选）ELF → 直接跑。
- 缺约束或缺产物 → 先跑一遍，让工具把"缺什么"逐条说出来，不要替用户猜。
- 想让我"估一个大概" → 拒绝。这个仓库的第一条规矩就是不估值。

## 命令

```powershell
# 只跑确定性部分，不需要任何密钥，最适合 CI 与复核
python tools/migrate.py --constraints <约束> --old <旧硬件> [--elf <ELF>] --no-llm

# 带双模型分工：DeepSeek 出迁移方案，MiniMax 调工具核验并汇总
python tools/migrate.py --constraints <约束> --old <旧硬件> [--elf <ELF>] --run runs

# 单点排查
python tools/clock_tree.py --constraints <约束> --device <器件>
python tools/fw_size.py --elf <ELF> --device <器件>
python tools/gate.py --constraints <约束> --old <旧硬件> [--elf <ELF>]
```

退出码 `PASS=0 / FAIL=1 / PENDING=2`。

## 三条不许破的规矩

1. **模型不算物理题。** 频率、时序、体积只能来自 `tools/`，模型给的数字一律视为未经证实。
2. **PENDING 等于阻断。** 它和 FAIL 在放行上等价，区别只是"证伪"与"无知"。不许把 PENDING 说成 PASS，也不许拿"常见值"填坑。
3. **器件常数没核实就不签 PASS。** `devices/*.json` 里 `source.verified=false` 时，工具照算、照列越界项，但结论只能是 PENDING。要改这个开关，必须拿出手册页码。

## 数据怎么来、怎么补

- 板级事实：`tools/eda_import.py --sch <kicad_sch> --out design.json`（解析真实 KiCad 原理图，含引脚连接点校准）
- 约束生成：`tools/build_constraints.py --design design.json --device devices/xxx.json --pll/--apb1/--apb2 --assign SIGNAL=PIN ...`
- 引脚复用能力：`tools/pin_check.py --assign CAN1_TX=PB9`（拿 ST 官方开放引脚数据核对，不是猜）
- 器件身份与容量：`tools/fetch_device.py --code C12345 --out devices/xxx.json --merge`
- 芯片上限：`devices/*.json` 的 `clock` 段，`source.verified` 为 false 时只给 PENDING；证据清单见 `docs/DEVICE-VERIFICATION.md`

所有生成物都带来源：`design.json` 里有源文件 SHA-256，`constraints.json` 里有 `provenance` 与 `pin_capability`。

## 数据来路

- 器件身份与容量：`tools/fetch_device.py` 从公开器件库现拉，带 `source` 与 `fetched_at`。
- 引脚、时钟、体积：必须指向真实工程或公开手册。手编的数据不算数。
- 每次带模型的运行都会在 `runs/<时间戳>-<标签>/` 留下 `run.json`、`llm/`（逐次请求与响应）、`events.jsonl`、`REPORT.md`。删了记录，结论就不成立。

## 报告怎么写

报告分四段，顺序不能变：**确定性判决 → 迁移方案（模型，未验证）→ 执行记录（模型 + 工具调用）→ 复现命令**。
判决永远在最前面，且不允许被后面的文字改写。