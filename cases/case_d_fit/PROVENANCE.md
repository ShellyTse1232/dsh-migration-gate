# 案例 D 的固件来源

这个案例和案例 C 用**同一块板、同一份预算**，只是换了一个固件：一个放得下，一个放不下。
门禁必须给出相反的结论——否则它就只是一台"永远说不行"的机器。

| 项 | 值 |
| --- | --- |
| 来源 | ST 官方 STM32CubeF1 的 GPIO_IOToggle 示例 |
| 仓库 | https://github.com/STMicroelectronics/STM32CubeF1 |
| 目标板 | NUCLEO-F103RB（同为 STM32F103，64KB Flash 量级） |
| 许可证 | BSD-3-Clause（ST 的 Cube 许可） |
| 编译清单 | 取自示例自带的 Keil `Project.uvprojx`，共 10 个翻译单元 |
| 工具链 | xPack GNU Arm Embedded GCC 15.2.1（zip SHA-256 校验通过） |
| ELF SHA-256 | `892e3b9ccaf677dabaecd2e958c73618edc4edae74ec58f9cdac98d0d8616f4f` |
| 链接结果 | FLASH 3216 B / RAM 1608 B（`--print-memory-usage`） |

## 这不是"随便编个空壳"

源码是 ST 官方示例（main.c + stm32f1xx_it.c + system + BSP + 5 个 HAL 源 + GCC startup），
按示例自带的链接脚本链接。构建脚本与完整证据（readelf -h/-S、size、size -A、map）在
[docs/BUILD.md](../../docs/BUILD.md) 里有可复现步骤。

## 两个 ELF 的对比

| | 案例 C | 案例 D |
| --- | --- | --- |
| 固件 | Black Magic Probe native（产品固件） | ST CubeF1 GPIO_IOToggle（官方示例） |
| Flash 实测 | 94,140 B | 3,216 B |
| 预算 | 65,536 B | 65,536 B |
| 结论 | **FAIL**（超 28,604 B） | 体积判据 **PASS** |

案例 D 的总判决仍是 PENDING——因为型号核实与时钟上限这两道判据还没证据。这不是矛盾：
**一道判据通过，不代表整条链路放行。**
