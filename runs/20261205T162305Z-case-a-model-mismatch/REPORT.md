# 迁移评审报告：case-a-model-mismatch

- 运行记录：`runs\20261205T162305Z-case-a-model-mismatch`
- 约束文件：`D:\EDA\dsh-migration-gate\constraints.json`
- 旧硬件：`D:\EDA\dsh-migration-gate\cases\case_a\old_device.json`
- 固件产物：未提供
- 器件常数：`D:\EDA\dsh-migration-gate\devices\stm32f407vgt6.json`

## 一、总判决（确定性工具产出，模型无权修改）

**FAIL**

| 环节 | 判决 | 说明 |
| --- | --- | --- |
| 型号一致性 | FAIL | 型号错配，阻断 |
| 时钟与 CAN 位时序 | 跳过 | 前置型号校验失败，未执行 |
| 固件体积 | 跳过 | 前置型号校验失败，未执行 |

## 二、迁移方案（DeepSeek / architect，未经验证）

**迁移被型号一致性门禁阻断：目标器件 STM32F407VGT6 未核实且数据源仍为旧芯片 STM32F103C8T6，时钟与固件体积两项门禁均未执行，当前不可放行。**

卡点：
- FAIL 型号一致性：目标器件 part_number 为 EXAMPLE_UNVERIFIED 占位，source 与 datasheet_rev 为空，verified=false；旧硬件数据源仍指向 STM32F103C8T6（LCSC C8734），型号错配导致后续时钟与体积计算无有效输入。
- PENDING 时钟与 CAN 位时序：前置型号校验失败未执行；sysclk_hz、hse_hz、hsi_hz、PLL 参数、AHB/APB 分频及 CAN 500kbps 位时序（prescaler/bs1/bs2/sjw/采样点）全部为空，且要求由 clock_tree 从器件数据计算，人工填写无效。
- PENDING 固件体积：前置型号校验失败未执行；Flash/RAM/stack/heap 的 capacity 与 used 均为空，measured_from 与 measured_by 为空，未提供 fw_size 真实构建产物测量。

| 编号 | 动作 | 类型 | 具体内容 | 由谁验证 |
| --- | --- | --- | --- | --- |
| A1 | 锁定并核实目标器件数据源 | constraint | 确认 STM32F407VGT6（LQFP100）为最终目标型号，补齐 datasheet_rev 与官方 source，将 verified 置为 true、value_status 脱离 EXAMPLE_UNVERIFIED；同时把旧硬件数据源从 STM32F103C8T6 切换到目标器件数据，消除型号错配。 | gate |
| A2 | 用 clock_tree 生成时钟树与 CAN 位时序 | firmware | 基于核实后的 F407 器件数据，由 clock_tree 计算 sysclk_hz、HSE/HSI、PLL 的 M/N/P/Q、AHB/APB1/APB2 分频，以及 500kbps CAN 的 prescaler、bs1_tq、bs2_tq、sjw_tq、sample_point_pct，全部字段标注 computed_by=clock_tree，禁止人工填写。 | clock_tree |
| A3 | 按 F407 资源重定体积预算并实测 | firmware | 以 F407VGT6 的 Flash/RAM 容量为 capacity，用 fw_size 测量真实构建产物的 flash_bytes.used、ram_bytes.used、stack/heap 占用并计算 headroom，填写 measured_from 与 measured_by，verified 置 true。 | fw_size |
| A4 | 核对 LQFP100 封装与引脚迁移约束 | hardware | 旧件为 48-pin LQFP、新件为 LQFP100，需核对电源/地、晶振、CAN 收发器、调试口与启动模式引脚在新封装上的映射，形成引脚迁移约束清单，避免仅改型号而硬件连接不匹配。 | manual |

下一步该补：
- 补齐 STM32F407VGT6 的 datasheet_rev 与官方 source，并将 verified 置 true
- 将旧硬件 device_ref 与数据源切换到目标器件，重跑型号一致性门禁
- 在型号门禁 PASS 后运行 clock_tree，产出时钟树与 500kbps CAN 位时序
- 在型号门禁 PASS 后运行 fw_size，产出 Flash/RAM/stack/heap 实测数据
- 复核 LQFP48→LQFP100 引脚映射与电源、晶振、CAN、调试口连接

## 三、执行记录（MiniMax / runner）

工具调用 5 次：read_constraints、run_model_check、run_clock_tree、run_fw_size、run_gate

## 结论

**总判决：FAIL（不可放行）** —— 来自 `run_gate` 输出：`verdict: "FAIL"`。

### 逐项核对

**1. 型号一致性 → FAIL**（`run_model_check`）
- 目标型号 = STM32F407VGT6，工程实际 = STM32F103C8T6
- 原因：数据源还停在旧芯片，后续计算无意义
- 补充依据（`read_constraints`）：`target_mcu_model.source = null`、`datasheet_rev = null`、`verified = false`、`value_status = EXAMPLE_UNVERIFIED`

**2. 时钟与 CAN 位时序 → PENDING**（`run_clock_tree`）
- 工具直接执行后返回 `PENDING`，原因：`clock_requirements.pll.source 未填写（应为 HSE 或 HSI）`
- `run_gate` 中该阶段标记 `skipped: true`，原因「前置型号校验失败，未执行」

**3. 固件体积 → PENDING**（`run_fw_size`）
- 工具返回 `PENDING`，原因：`没有可测量的 ELF 产物：None`
- `run_gate` 中该阶段标记 `skipped: true`，原因「前置型号校验失败，未执行」

### 与方案的偏差

方案中三项判决（FAIL / PENDING / PENDING）与工具输出一致，无改判。需说明的两点：

- 方案的 clock_tree PENDING 归因写的是「前置未执行」，而工具在独立调用时已实际执行，阻断原因是 `pll.source` 未填（`pll.source/m/n/p/q`、AHB/APB1/APB2 分频、CAN 位时序全部为 null）；方案提到「人工填写无效」的约束与契约一致（`clock_requirements.verified = false`，要求由 clock_tree 计算）。
- 方案的 fw_size PENDING 归因写的是「前置未执行」，工具实际执行后阻断原因是 ELF 产物缺失（`elf = null`，`memory_budget.used` 全为 null、`measured_from`/`measured_by` 为空）。

### 放行前必须完成（按 `run_gate` 的 blocking_reasons 与 `next_checks`）

1. 补齐 STM32F407VGT6 的 `source`、`datasheet_rev`，`verified` 置 true（器件文件 `devices/stm32f407vgt6.json` 的 `source.verified` 仍为 false，工具不会签发 PASS）。
2. 将旧硬件 `device_ref` 与数据源从 STM32F103C8T6 切到目标器件，重跑型号一致性门禁。
3. 型号门禁 PASS 后运行 clock_tree，产出 sysclk/PLL M,N,P,Q/AHB/APB1/APB2 与 500 kbps CAN 的 prescaler/bs1/bs2/sjw/采样点。
4. 型号门禁 PASS 后提供真实构建产物 ELF，运行 fw_size 得到 Flash/RAM 实测与余量，并单独给出 stack/heap 预算。
5. 补 `pins_mapping` 中 CAN1_TX/CAN1_RX 的 target_pin/alt_function/source（当前全为 null），并复核 LQFP48→LQFP100 的电源、晶振、CAN、调试口映射（A4 标注 `verified_by: manual`，工具无法核验，仍为人工项）。

## 四、复现

python tools/migrate.py --constraints constraints.json --old cases/case_a/old_device.json --no-llm

带上模型时的完整命令与逐次调用记录见运行目录下的 run.json、llm/、events.jsonl。