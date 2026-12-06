# 迁移评审报告：case-c-size

- 运行记录：`runs\20261205T163938Z-case-c-size`
- 约束文件：`D:\EDA\dsh-migration-gate\cases\case_c_size\constraints.json`
- 旧硬件：`D:\EDA\dsh-migration-gate\cases\case_c_size\old_device.json`
- 固件产物：`D:\EDA\dsh-migration-gate\cases\case_c_size\fw.elf`
- 器件常数：`D:\EDA\dsh-migration-gate\devices\stm32f103c8t6.json`

## 一、总判决（确定性工具产出，模型无权修改）

**FAIL**

| 环节 | 判决 | 说明 |
| --- | --- | --- |
| 型号一致性 | PENDING | 型号一致，但未经手册核实 |
| 时钟与 CAN 位时序 | PENDING | 无法计算 |
| 固件体积 | FAIL | 已测量 |

## 二、迁移方案（DeepSeek / architect，未经验证）

**体积门禁已 FAIL（Flash 94140 > 65536 字节，超 28604 字节），型号一致性与时钟/CAN 位时序仍为 PENDING；本次改版卡在固件体积超限，需先裁剪固件并补齐时钟与器件核实证据。**

卡点：
- FAIL 固件体积：fw_size 从 cases/case_c_size/fw.elf 实测 Flash 94140 字节，超出 65536 字节容量 28604 字节；另有 .stack@0x20000000、.data@0x20001000、.bss@0x20001170 三个段落在未登记内存区域，RAM 合计无法归区；栈与堆不在 ELF 内，未纳入测量。
- PENDING 型号一致性：目标器件与旧硬件均为 STM32F103C8T6 / LQFP48 / C8734，但 verified=false，未经手册核实，无法确认测的是同一颗芯片。
- PENDING 时钟与 CAN 位时序：器件文件 devices/stm32f103c8t6.json 没有 clock 段（时钟上限未收录），clock_tree 无法计算与校验，时钟需求各字段亦为空。

| 编号 | 动作 | 类型 | 具体内容 | 由谁验证 |
| --- | --- | --- | --- | --- |
| A1 | 裁剪固件使 Flash 回到容量内 | firmware | 针对 fw.elf 实测 94140 字节超出 65536 字节的 28604 字节缺口，裁剪或移除不需要的代码与数据（如未用外设驱动、调试字符串、冗余库），目标为 fw_size 实测 used ≤ 65536 且保留合理余量；不得以估算替代实测。 | fw_size |
| A2 | 补齐内存区域登记并单独给出栈堆预算 | constraint | 在器件/链接脚本中登记 .stack@0x20000000、.data@0x20001000、.bss@0x20001170 所在内存区域，使 RAM 合计可归区；并在 memory_budget 中单独填写 stack_bytes 与 heap_bytes 的 capacity/used，因为栈与堆不在 ELF 内、当前测量不含它们。 | fw_size |
| A3 | 补录器件 clock 段并完成时钟与 CAN 位时序校验 | constraint | 在 devices/stm32f103c8t6.json 中补录时钟上限等 clock 段信息，并填写时钟需求（sysclk_hz、hse_hz、hsi_hz、PLL 的 source/m/n/p/q、AHB/APB 分频、CAN 位时序参数），交由 clock_tree 计算校验，使该环节从 PENDING 转为可判定。 | clock_tree |
| A4 | 核实目标器件型号与容量 | hardware | 依据 STMicroelectronics 手册核实 STM32F103C8T6（LQFP48，LCSC C8734）的型号与 Flash 65536 / RAM 20480 容量，将目标器件 verified 置为 true，确认测量对象与旧硬件为同一颗芯片。 | manual |

下一步该补：
- 重跑 tools/fw_size.py 测量裁剪后的 cases/case_c_size/fw.elf，确认 Flash used ≤ 65536 且 RAM 各段可归区
- 在 memory_budget 中补填 stack_bytes 与 heap_bytes 预算后重跑体积门禁
- 补录 devices/stm32f103c8t6.json 的 clock 段并填写时钟需求，运行 clock_tree 校验时钟与 CAN 位时序
- 按手册核实器件型号与容量，将目标器件 verified 置为 true
- 全部补齐后重跑 gate，确认 verdict 由 FAIL/PENDING 转为 PASS

## 三、执行记录（MiniMax / runner）

工具调用 5 次：read_constraints、run_fw_size、run_model_check、run_clock_tree、run_gate

## 核实结果（工具输出逐条对应）

**总判决：run_gate → FAIL**
唯一否决项为固件体积；型号一致性、时钟/CAN 位时序两项按工具输出照抄为 PENDING。

### 1. 固件体积 —— FAIL（run_fw_size / run_gate 一致）
- Flash 实测 94140 B，容量 65536 B，超出 **28604 B**（余量 −28604）。
- RAM 已用 7924 B / 容量 20480 B，余量 12556 B。
- 警告：3 个段落落在**未登记内存区域**，已计入 RAM 合计但无法归区：`.stack@0x20000000`、`.data@0x20001000`、`.bss@0x20001170`。
- 警告：栈与堆不在 ELF 内，本次测量不含，需在 memory_budget 单独给预算。

### 2. 型号一致性 —— PENDING（run_model_check）
- 目标型号 = STM32F103C8T6，工程实际 = STM32F103C8T6，型号字符串一致。
- 原因：`target_mcu_model.verified=false`，未经手册核实。

### 3. 时钟与 CAN 位时序 —— PENDING（run_clock_tree）
- 原因：器件文件没有 clock 段（时钟上限未收录），无法校验；`computed`/`checks`/`can` 均为空。
- read_constraints 印证：`clock_requirements` 各字段（sysclk/hse/hsi/PLL/AHB/APB/CAN 位时序）全为 null。

### 4. 输入完整性（read_constraints）
- `memory_budget` 中 flash/ram 的 used、headroom 为 null，stack_bytes/heap_bytes 的 capacity、used 全为 null；`gate.verdict` 初始为 PENDING、`evaluated_by` 为空。

### 方案动作与核验归属
| 动作 | 状态 | 依据 |
|---|---|---|
| A1 裁剪固件至 Flash ≤ 65536 | 未完成，阻塞中 | fw_size 实测超 28604 B |
| A2 登记内存区域 + 补栈堆预算 | 未完成 | fw_size 报 3 段落未登记；栈堆未测 |
| A3 补录 clock 段与时钟需求 | 未完成 | clock_tree PENDING |
| A4 手册核实型号与容量、置 verified=true | 未完成 | run_model_check 因 verified=false 判 PENDING |

**结论：本次迁移不可放行。** 需先按 A1 裁剪固件使 fw_size 实测 Flash used ≤ 65536，并完成 A2–A4，再重跑 run_gate 将总判决转为 PASS。

## 四、复现

python tools/migrate.py --constraints cases/case_c_size/constraints.json --old cases/case_c_size/old_device.json --elf cases/case_c_size/fw.elf --no-llm

带上模型时的完整命令与逐次调用记录见运行目录下的 run.json、llm/、events.jsonl。