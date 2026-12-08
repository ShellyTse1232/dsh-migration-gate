**案例 B 结论**

**总判决：PASS**（三个环节全部 PASS：型号一致性、时钟与 CAN 位时序、固件体积）

**时钟关键数字（来自 run_clock_tree / run_gate）**
- PLL 源：HSE 8 MHz；VCO 输入 1.000 MHz（≤2.000 MHz，下限 1.000 MHz）；VCO 输出 336.000 MHz（≤432.000，下限 100.000）
- SYSCLK = HCLK = 168.000 MHz（上限 168.000）
- PCLK1 (APB1) = 42.000 MHz（上限 42.000）；PCLK2 (APB2) = 84.000 MHz（上限 84.000）
- 分频：PLL_M=8（2..63）、PLL_N=336（50..432）、PLL_P=2、AHB /1、APB1 /4、APB2 /2
- PLL48 (USB/SDIO) = 48.000 MHz，目标 48.000 MHz ±4800 Hz
- CAN：f_CAN = 42.000 MHz，波特率 500000 bps；最接近 87.5% 采样点的方案为 85.71%（偏差 1.79%），候选如 prescaler 6 / bs1 11 tq / bs2 2 tq / 总 14 tq，实际波特率 500000.0 bps

**体积占用（来自 run_fw_size）**
- Flash：已用 352 B / 容量 1048576 B，余量 1048224 B；段：.isr_vector 64 B、.text 288 B
- RAM：已用 3072 B / 容量 196608 B，余量 193536 B；全部在 SRAM1（3072 B），SRAM2 与 CCM 为 0
- 提示：RAM 的 3072 B 含链接脚本预留的栈/堆 `._user_heap_stack`，不对应任何 C 变量
