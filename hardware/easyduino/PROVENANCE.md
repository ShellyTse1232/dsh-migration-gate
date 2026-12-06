# 来源与许可：Easyduino STM32F103 Blue Pill

本目录下的 KiCad 原理图**不是本项目画的**，是导入的真实开源硬件工程，用于验证
"从 EDA 源文件读约束"这条链路。

| 项 | 值 |
| --- | --- |
| 仓库 | https://github.com/Hanqaqa/Easyduino |
| 文件 | `STM32F103 Bluepill/Easyduino_STM32F103.kicad_sch` |
| 提交 | `53b14b66d64f25c55f88971c1c1b51656126bd30`（master，2026-06-28） |
| 许可证 | CERN-OHL-P-2.0（见本目录 `License.txt`） |
| 大小 | 227,708 字节 |
| SHA-256 | `3a79648a8263cb2281be9e05e97d8ec4854de0473aafa39401070abbab7a613c` |
| 主控 | STM32F103C8Tx，LQFP-48（`Package_QFP:LQFP-48_7x7mm_P0.5mm`） |
| 晶振 | Y1 = 8 MHz，接 PD0/PD1 |

## 这份原理图提供了什么

`tools/eda_import.py` 解析后得到 `design.json`，其中 48 个引脚全部落到了网络上：

- 电源：`+3.3V` / `GND`（VDD/VSS/VDDA/VSSA/VBAT）
- USB：PA11 = `USB_D-`，PA12 = `USB_D+`
- 调试：PA13 = `SWDIO`，PA14 = `SWCLK`
- 复位与启动：NRST、BOOT0
- 其余引脚按位号命名（`PA0`…`PB15`），接到排针

## 这份原理图**不能**提供什么

- 引脚复用（AF）编号：那是芯片手册的表，不是电路图的信息。
- 外设上限（总线频率、PLL 范围）：同样来自数据手册。

所以 `constraints.json` 里凡是本文件推断不出来的字段，一律留空并标 `verified: false`，
门禁会据此给出 PENDING 而不是 PASS。
