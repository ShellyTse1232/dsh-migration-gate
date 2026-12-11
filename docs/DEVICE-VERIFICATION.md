# 器件证据清单

PASS 需要证据。这份文档说清楚：**每个器件常数是从哪一页抄来的**、哪条还没核实、以及怎么复核。

## 0. 现在的状态

| 器件 | 时钟上限 | 引脚复用能力 | AF 编号 | 容量 |
| --- | --- | --- | --- | --- |
| STM32F407VGT6 | **已核实**（16 条，带页码） | 已核实（ST 开放引脚数据） | 已核实（Table 9，4 个引脚） | 公开器件库记录 |
| STM32F103C8T6 | **已核实**（26 条，带页码） | 未涉及 | 未涉及 | 公开器件库记录（数据手册旁证） |

F407 的核对记录在 `devices/stm32f407vgt6.json` 的 `source.verification` 数组里，
F103 的在 `devices/stm32f103c8t6.json` 里，每条含 `field / value / doc / table / page / quote`。

## 1. 文档

本机用的是这四份（不入库，见第 4 节的获取方式）：

| 文档 | 版本 | 文件 |
| --- | --- | --- |
| STM32F405xx/407xx 数据手册 | **DS8626 Rev 8**（DocID022152, 2016-09） | `research/manuals/DS8626_STM32F407ZGT6.pdf`（202 页） |
| STM32F4 参考手册 | **RM0090 Rev 15**（DocID018909, 2017-07） | `research/manuals/RM0090.pdf`（1745 页） |
| STM32F103x8/xB 数据手册 | **DS5319 Rev 20**（2025-07） | `research/manuals/DS5319_STM32F103C8.pdf`（114 页） |
| STM32F10xxx 参考手册 | **RM0008 Rev 21**（2021-02） | `research/manuals/RM0008.pdf`（1136 页） |

## 2. 逐条证据

| 常数 | 值 | 出处 |
| --- | --- | --- |
| `sysclk_max_hz` / `hclk_max_hz` | 168 MHz | DS8626 Table 14 p.79（VOS=1）；RM0090 p.217 |
| `apb1_max_hz` | 42 MHz | DS8626 Table 14 p.79；RM0090 p.217、p.229（PPRE1） |
| `apb2_max_hz` | 84 MHz | DS8626 Table 14 p.79；RM0090 p.217、p.229（PPRE2） |
| `pll_vco_in_min/max_hz` | 1 / 2 MHz | RM0090 p.227 |
| `pll_vco_out_min/max_hz` | 100 / 432 MHz | RM0090 p.227 |
| `pll_m_min/max` | 2 / 63 | RM0090 p.227 |
| `pll_n_min/max` | 50 / 432 | RM0090 p.227 |
| `pll_p_allowed` | 2, 4, 6, 8 | RM0090 p.227 |
| `pll_q_min/max` | 2 / 15 | RM0090 p.226 |
| `pll48_target_hz` | 48 MHz | RM0090 p.226 |
| `hsi_hz` | 16 MHz | RM0090 p.218 |
| `hse_min/max_hz` | 4 / 26 MHz | DS8626 p.101 |
| `ahb_prescalers` | 1,2,4,8,16,64,128,256,512 | RM0090 p.230 |
| `apb1/apb2_prescalers` | 1,2,4,8,16 | RM0090 p.229 |
| `memory.regions` | SRAM1 112 KB / SRAM2 16 KB / CCM 64 KB | RM0090 p.59、p.62、p.68 |

### F103C8T6（DS5319 Rev 20 + RM0008 Rev 21）

| 常数 | 值 | 出处 |
| --- | --- | --- |
| `sysclk_max_hz` | 72 MHz | DS5319 p.1（72 MHz maximum frequency）；RM0008 p.102（PLL 输出不得超过 72 MHz） |
| `hclk_max_hz` | 72 MHz | DS5319 Table 9 p.38；RM0008 p.93 |
| `apb1_max_hz` | 36 MHz | DS5319 Table 9 p.38；RM0008 p.103（PPRE1 警告） |
| `apb2_max_hz` | 72 MHz | DS5319 Table 9 p.38；RM0008 p.93 |
| `pll_vco_in_min/max_hz` | 1 / 25 MHz | DS5319 Table 27 p.56（fPLL_IN） |
| `pll_vco_out_min/max_hz` | 16 / 72 MHz | DS5319 Table 27 p.56（fPLL_OUT） |
| `pll_m_min/max` | 1 / 2 | RM0008 p.102（PLLXTPRE） |
| `pll_n_min/max` | 2 / 16 | RM0008 p.102（PLLMUL） |
| `pll_p_allowed` | 1 | RM0008 p.103（SW=10 时 SYSCLK=PLLCLK；寄存器里没有 PLL 输出分频位） |
| `pll48_target_hz` | 48 MHz | RM0008 p.96（PLL 须输出 48 或 72 MHz 以提供 48 MHz USBCLK） |
| `hsi_hz` | 8 MHz | DS5319 Table 24 p.54 |
| `hse_min/max_hz` | 4 / 16 MHz | DS5319 p.52 |
| `ahb_prescalers` | 1,2,4,8,16,64,128,256,512 | RM0008 p.103（HPRE） |
| `apb1/apb2_prescalers` | 1,2,4,8,16 | RM0008 p.103（PPRE1）、p.102（PPRE2） |
| `can.bs1/bs2/sjw` | 1..16 / 1..8 / 1..4 TQ | RM0008 p.670 |
| `can.prescaler_min/max` | 1 / 1024 | RM0008 p.671（tq = (BRP[9:0]+1) × tPCLK） |
| `can.bus` / `can.clock_max_hz` | APB1 / 36 MHz | RM0008 p.52（bxCAN1 在 APB1）；DS5319 Table 9 p.38 |
| `memory.regions` | SRAM 20 KB @0x2000 0000 | RM0008 p.53；DS5319 p.1、p.34 |

**F103 与 F407 的 PLL 结构不同**，映射约定与两条边界写在 `devices/stm32f103c8t6.json` 的
`source.design_notes.model_fit`：m = PLLXTPRE、n = PLLMUL、p = 1、q 不适用；HSI 作 PLL 源时
必须配 m=2；不要填 q（F103 的 USB 时钟走 USBPRE 的 /1 或 /1.5，工具只支持整数分频）。

### 一个不是芯片常数的数

`pll48_tolerance_hz = 4800`（±100 ppm）是**本项目的设计容差**，不是芯片参数：USB FS 规范本身允许
±0.25%，这里取更严的值。它记在 `source.design_notes` 里，不参与"芯片常数是否核实"的判断。

## 3. 引脚复用与 AF 编号

- **能不能用**：`tools/pin_check.py` 拿 ST 官方开放引脚数据（BSD-3-Clause，commit `45c04599`）
  核对。案例 B 的四条映射全部通过，而 `CAN1_TX=PA11` 会被直接拒绝。
- **AF 几**：`devices/evidence/STM32F407VGTx.af-map.json` 收录了 DS8626 Table 9（p.62-63）里
  PA11/PA12/PB8/PB9 四行的原文，`tools/build_constraints.py --af-map` 会把编号填进 `alt_function`，
  并带上页码。案例 B 的结果：CAN1_TX=PB9 AF9、CAN1_RX=PB8 AF9、USB_DM=PA11 AF10、USB_DP=PA12 AF10。

## 4. 这些 PDF 怎么来的（可复现）

F407 的两份（2026-12-06）：ST 官网（`www.st.com`）对本机直接返回 **HTTP 567**，Wayback 也连不上。
最终用的是公开镜像：

```
https://git.un-hack-bar.de/UNHB/DFI/raw/commit/61233ae6c9eb9868891e22a40d5d66917483b45f/eigener_ctrl/docs/STM32F407_reference_manual.pdf
https://git.un-hack-bar.de/UNHB/DFI/raw/commit/61233ae6c9eb9868891e22a40d5d66917483b45f/eigener_ctrl/docs/STM32F407ZGT6.pdf
```

单流下载只有 7 KB/s，所以用了 12–16 路 HTTP Range 分片并发（脚本思路见 `docs/BUILD.md` 第三节的踩坑记录）。
下载后校验：RM0090 可解析 1745 页、首页为 "DocID018909 Rev 15"；数据手册 202 页、首页为
"DocID022152 Rev 8"。**页码引用以这两份为准**——如果你手上是别的版本，页码会有偏移，但表格与数值不变。

F103 的两份（2026-12-11）：这次 ST 官网可以直接下载，不需要镜像：

```
https://www.st.com/resource/en/datasheet/stm32f103c8.pdf
https://www.st.com/resource/en/reference_manual/cd00171190-stm32f101xx-stm32f102xx-stm32f103xx-stm32f105xx-and-stm32f107xx-advanced-arm-based-32-bit-mcus-stmicroelectronics.pdf
```

下载后校验：DS5319 首页为 "DS5319 Rev 20 / July 2025"，可解析 114 页；RM0008 首页为
"RM0008 Rev 21 / February 2021"，可解析 1136 页。**页码引用以这两份为准**（页眉的 `N/总页数`）。

## 5. 还没做的

- **案例 C/D 的时钟判据仍是 PENDING**，但原因不是缺器件常数：这两个案例只验体积，约束里把时钟段留空了。
  要给它们出时钟判决，需要补一份 F103 的时钟约束（PLL 源、m/n/p、三个分频），并按上面的映射约定写。
- **F103 的引脚复用能力与 AF 编号没有录入**（案例 C/D 不做引脚判定，所以不影响现有结论）。
- **AF 表只覆盖四个引脚**。其他引脚要用，按第 3 节同样的方式抽取并记录页码，别手打。
- **没有上板验证**。所有结论都停留在"手册 + 编译产物"层面，不是硬件实测。