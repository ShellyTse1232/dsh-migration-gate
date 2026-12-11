# 本地构建链路：从零到真实 ELF

这份文档回答一个问题：**这台机器能不能自己编出真实的 STM32 固件？**
能，但从零开始，而且踩过一串坑。步骤写在这里，换台机器照做即可。

## 1. 工具链

本机原本**没有任何 ARM 工具链**（`arm-none-eabi-gcc` / `readelf` / `size` / `make` 全部缺失，
Keil / IAR 也不存在）。用的是免安装 zip：

| 项 | 值 |
| --- | --- |
| 发行版 | xPack GNU Arm Embedded GCC **15.2.1-1.1**（binutils 2.45.1） |
| 下载 | https://github.com/xpack-dev-tools/arm-none-eabi-gcc-xpack/releases/download/v15.2.1-1.1/xpack-arm-none-eabi-gcc-15.2.1-1.1-win32-x64.zip |
| 大小 | 335,571,206 B |
| SHA-256 | `bae6a3d1667697ce750c3b13d6d26d80973ecedc2cc87bf04869e83447fd93ea` |
| 解压 | `tar -xf xpack-arm-none-eabi-gcc-15.2.1-1.1-win32-x64.zip -C .toolchain` |
| 位置 | `.toolchain/xpack-arm-none-eabi-gcc-15.2.1-1.1/`（整个 `.toolchain/` 已被 gitignore） |

**下载注意事项**（实测，不是猜测）：本机到 GitHub release CDN 单流只有 40–50 KB/s；
32 路并发会在 41 MB 处被每 IP 限流归零；8 路分片并发稳定在 205–257 KB/s。
Python `urllib` 连该 CDN 直接 `WinError 10060`，必须用 `curl.exe` 做范围请求。

## 2. 源码：ST 官方示例，不是手写空壳

编译对象是 **STM32CubeF1 → `Projects/STM32F103RB-Nucleo/Examples/GPIO/GPIO_IOToggle`**（NUCLEO-F103RB）。
编译清单直接取自该示例自带的 Keil `Project.uvprojx`，共 10 个翻译单元。

| 仓库 | 用途 | commit |
| --- | --- | --- |
| STMicroelectronics/STM32CubeF1 | 示例工程（main / it / .ld / startup） | `00d2a981b48948ac03d3fc7cd4940eeb5414cc5a` |
| STMicroelectronics/stm32f1xx_hal_driver | HAL 驱动 | `a56ee24aeeff053494f33c4e8fc9598cf569f0d0` |
| STMicroelectronics/cmsis-device-f1 | CMSIS 器件头 | `c8e9a4a4f16b6d2cb2a2083cbe5161025280fb22` |
| STMicroelectronics/cmsis_core | CMSIS Core | `1f0cb46299afcb71934d25ce1763915d407c2a5b` |
| STMicroelectronics/stm32f1xx-nucleo-bsp | 板级支持 | `7cf1eeded2cf3c8c441b685bb60f696544ba285a` |

许可证：ST 的 Cube 包是 BSD-3-Clause，HAL 与 CMSIS 同样是宽松许可。

## 3. 产物与口径

`cases/case_d_fit/fw.elf` 就是这次构建的结果：

- ELF32 / little-endian / ET_EXEC / `e_machine = 0x28 (EM_ARM)`
- `.isr_vector` 268 B、`.text` 2,892 B、`.rodata` 36 B、`.data` 12 B、`.bss` 52 B
- 链接脚本额外预留 `._user_heap_stack` 1,540 B（NOBITS，不出字节）
- **Flash 3,216 B / 64 KB；RAM 1,608 B / 20 KB**
- SHA-256 `892e3b9ccaf677dabaecd2e958c73618edc4edae74ec58f9cdac98d0d8616f4f`（`--clean` 重建后哈希一致）

这组数字和 `tools/fw_size.py` 的测量对上：工具按"只读段 + 已加载可写段的初值"算 Flash，
`.data` 的初值同时占 Flash 与 RAM，`.bss` 只占 RAM——这正是 ELF 链接的通行口径。

## 4. 三条必须说清的限制

1. **没上板跑。** 本机没有 ST-Link，也没有 NUCLEO 实物。结论止于"能编译、能链接、节区与机器码正确"，
   **不是硬件验证**。别把"编过了"说成"跑通了"。
2. **ELF 646,984 B 不等于固件体积。** 大头是调试信息（`.debug_str` 约 503 KB）；
   真正烧进 Flash 的是 3,216 B。用文件大小判断固件体积是最常见的误读。
3. **源码是浅克隆的 master HEAD**（commit 已记录），未按 SHA 硬锁定；工具链 zip 是 SHA-256 硬锁定的。
   要完全可复现，把上面的 commit 换成 `git checkout <sha>` 即可。

## 5. 复现命令

```powershell
# 1) 工具链（已有则跳过）
python research\toolchain\fetch_toolchain.py --threads 8

# 2) 构建（脚本在 .toolchain 与 research 下，均不入库）
python research\toolchain\build.py

# 3) 用本仓库的门禁量它
python tools\fw_size.py --elf cases\case_d_fit\fw.elf --device devices\stm32f103c8t6.json
python tools\run_cases.py
```
## 6. 第二个例子：最小 STM32F407 固件（案例 B 用）

ST 的 F1 示例解决的是"能不能编"，案例 B 还需要一份**时钟树与约束文件一致**的 F407 产物，
所以仓库里带了一个最小 F407 固件：`examples/f407_minimal/`。

```powershell
python examples/f407_minimal/build.py --out cases/case_b_clock/fw.elf
```

```
Memory region         Used Size  Region Size  %age Used
           FLASH:         448 B         1 MB      0.04%
             RAM:          3 KB       128 KB      2.34%
```

它不是空壳：向量表、`.data` 拷贝、`.bss` 清零、HSE 起振等待、PLL(M=8/N=336/P=2/Q=7)
配置、总线分频(AHB /1、APB1 /4、APB2 /2)、Flash 等待周期 5 WS、CAN1(PB8/PB9) 与 USB(PA11/PA12) 的复用配置，全是真的。
**这些参数与 `cases/case_b_clock/constraints.json` 里声明的一致**——否则体积门禁测的
就是一份和案例无关的固件。

边界同样要说清：它是最小示例固件，不是产品固件；没上板跑过。