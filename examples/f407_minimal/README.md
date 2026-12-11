# 最小 STM32F407 固件（示例）

这份固件存在的目的只有一个：**给门禁一份真实的、时钟树与约束文件一致的 F407 构建产物。**

## 它做了什么

1. 等 HSE 起振（8 MHz，来自 `hardware/easyduino` 那块板的 Y1）；
2. 配 PLL：M=8 → VCO 输入 1 MHz，N=336 → VCO 输出 336 MHz，P=2 → SYSCLK 168 MHz，Q=7 → 48 MHz；
3. 配总线分频：AHB /1、APB1 /4（42 MHz）、APB2 /2（84 MHz）；
4. 配 Flash 等待周期 5 WS；
5. 翻转 PD12（F4Discovery 的绿灯）；
6. 把 CAN1（PB8/PB9，AF9）与 USB（PA11/PA12，AF10）配成复用——这张 `g_pin_cfg` 引脚表由 `tools/fw_pins.py` 解析，门禁用它核对「固件是否真的适配了约束」。

第 2、3 步的参数和 `cases/case_b_clock/constraints.json` 里声明的一模一样——这不是巧合，
是故意的：否则体积门禁测的就是一份和案例无关的固件，报告也就失去意义。

## 怎么编

```powershell
python examples/f407_minimal/build.py --out cases/case_b_clock/fw.elf
```

工具链（xPack GNU Arm Embedded GCC 15.2.1）不入库，获取方式见 [docs/BUILD.md](../../docs/BUILD.md)。
脚本会自动在 `.toolchain/` 下找 `arm-none-eabi-gcc`，找不到就明确报错，不会假装编译成功。

## 诚实的边界

- 这是**最小示例固件**，不是产品固件；它证明链路能编译、能量测，不证明业务功能。
- 没有上板跑过（本机没有 ST-Link / F407 实物），结论止于"能编译、节区正确"。
- 产物 5,636 字节里大部分是调试信息；真正烧进 Flash 的是 368 字节
  （`.isr_vector` + `.text`）。用文件大小判断固件体积是常见误读。
