# lceda-migration-gate

**立创 EDA 软硬件约束迁移门禁** · #嘉立创EDA AI生态热身赛

**硬件改版之后，固件还成立吗？** 这个仓库把这个问题变成可以被机器判定的东西：
读真实立创 EDA 工程里的板级事实，用确定性工具核对型号、来源新鲜度、引脚占用与复用、
固件适配（引脚 + 时钟 + CAN）、时钟与 CAN 位时序、固件体积；给了改版后的新板网表，
再做旧板→新板的网络 diff，检查每处改动是否被约束声明覆盖。输出 PASS / FAIL / PENDING，
并且**在没有证据时拒绝放行**。

它不是"AI 帮你估一下"。恰恰相反——它存在的意义是拦住那些"算得出但没人担保"的结论。

---

## 1. 三态语义（先看这个，再看别的）

| 结论 | 含义 | 是否放行 |
| --- | --- | --- |
| `PASS` | 每条判据都由确定性工具或已核实的数据支撑，且全部通过 | 是 |
| `FAIL` | 至少一条判据被证伪（型号错配、超限、位时序不可实现） | 否 |
| `PENDING` | 缺输入或缺证据，无法判定 | **否**，且不得降级为 `PASS` |

`PENDING` 与 `FAIL` 在放行上等价，区别只有归因：FAIL 是证伪，PENDING 是无知。
**无知不能当作通过**——这是整个仓库的第一条纪律，也是所有设计取舍的来源。

## 2. 七道判据

| 判据 | 工具 | 它到底在算什么 |
| --- | --- | --- |
| 型号一致性 | `tools/gate.py` | 目标主控与工程实际主控是否同一颗；不一致直接阻断，不再往下算 |
| 旧板事实来源 | `tools/gate.py` | 声明的工程快照（`enet_sha256`）与 `old_device` 里的是不是同一次；手写件必须显式声明 `synthetic` |
| 旧板 → 新板变化 | `tools/gate.py`（`--new`） | 旧板与新板的网表 diff：变化的引脚必须被 `pins_mapping` 声明（`target_pin` 或 `previous_pin`），且新板网络与 `board_net` 一致。不给新板网表时这条不执行，迁移结论恒为 `PENDING` |
| 引脚占用与复用 | `tools/gate.py` + `tools/pin_check.py` | 目标脚在板级事实里是否已被别的网络占用；这颗片子能不能把它复用成该信号（ST 官方引脚数据）。给了 `--new` 就以新板为准 |
| 固件适配性 | `tools/gate.py` + `tools/fw_pins.py` | 固件里真的把信号配到了约束声明的那颗脚上吗；固件声明的时钟（HSE / PLL / 总线分频）与 CAN 位时序是否与约束一致（CubeMX `.ioc` 或固件 C 文件） |
| 时钟树与 CAN 位时序 | `tools/clock_tree.py` | PLL 反算、总线分频、VCO/总线上下限、PLL48 精度；CAN prescaler/BS/SJW 与采样点 |
| 固件体积 | `tools/fw_size.py` | 解析真实 ELF32，按"只读段+已加载可写段"口径算 Flash/RAM 占用 |

模型不参与任何一条的计算——它们连算这些数的函数都调不到，只能读工具输出。

## 3. 数据从哪来（这是本项目最较真的地方）

| 数据 | 来源 | 核实级别 |
| --- | --- | --- |
| 板级事实（引脚↔网络、晶振） | **真实立创 EDA 专业版工程**：云端记录流 → `.eprj3` → 客户端导出网表（`tools/epru2eprj3.py` → `netlist_check.py` → `enet_facts.py`）；另保留 KiCad 导入样例 `hardware/easyduino/` | 网表两侧逐字段对账；导入件有源文件 SHA-256 |
| 器件身份与容量 | 立创 / EasyEDA 器件库 API，`tools/fetch_device.py` 现拉，带 `source` 与 `fetched_at` | 有 URL 与时间戳 |
| 容量（Flash/RAM 大小） | 公开器件库记录，带 URL、字段名、拉取时间 | `memory.capacity_verified`，够判体积 |
| 引脚复用能力（这个脚能不能当 CAN1_TX） | ST 官方开放引脚数据（BSD-3-Clause），固定在 `devices/evidence/` | `tools/pin_check.py` 逐条核对，结论写进 constraints |
| 芯片上限（总线频率、PLL 范围） | ST 手册原文逐条摘录并记录页码：F407 用 DS8626 Rev 8 + RM0090 Rev 15，F103 用 DS5319 Rev 20 + RM0008 Rev 21 | `source.verification`：F407 16 条、F103 26 条，可核对 |
| 固件体积 | 真实构建产物 ELF | 可重放（命令写在案例里） |

**证据是分级的，不是一刀切。** 容量来自公开器件库（有 URL、有字段、有拉取时间）；芯片上限来自
ST 手册原文（逐条摘录 + 页码）。两类证据可信度不同，所以分两个开关：体积门禁看
`memory.capacity_verified`，时钟门禁看 `source.verified`。

`devices/stm32f407vgt6.json` 的 `source.verification` 里有 16 条核对记录，每条带文档名、
表号、页码和原文引文，例如：

```
field: apb1_max_hz   value: 42 MHz
doc:   DS8626 Rev 8  table: Table 14  page: 79
quote: fPCLK1 Internal APB1 clock frequency - 0 - 42 MHz
```

这类常数的正确集合以手册为准：AHB 预分频是 1/2/4/8/16/64/128/256/512（RM0090 p.230，没有 /32），
APB1/APB2 是 1/2/4/8/16（RM0090 p.229）。

**没有来源的东西一律标出来。** `source.verified=false` 时，工具照常算出全部数值、照常列出
越界项，但**不会签发 PASS**。

## 4. 历史样例：Easyduino Blue Pill（KiCad 导入，不是比赛底座）

这一节保留的是上一版走错方向的样例：它证明导入器只会报告图里有的东西。比赛底座是 §3 的立创 EDA 工程链路，不是这里。

`hardware/easyduino/` 下是导入的真实工程（不是本项目画的）：

- 仓库 https://github.com/Hanqaqa/Easyduino ，许可证 CERN-OHL-P-2.0，提交 `53b14b6`
- 文件 `STM32F103 Bluepill/Easyduino_STM32F103.kicad_sch`，227,708 字节
- `tools/eda_import.py` 解析后，48 个引脚**全部**落到网络上：USB 在 PA11/PA12、调试在
  PA13/PA14、8MHz 晶振接 PD0/PD1、电源与地齐全

解析器不猜几何：不同作者画的符号，"引脚连接点"落在 `(at)` 还是 `(at)+length/2` 并不一致，
所以它用图上的导线端点、结点、无连接标记做**实测校准**，并把选中的偏移量与命中数写进 `design.json`。
所有路径都要求能在仓库内复现，不接受截图或转述。

`tools/eda_import.py` 只报告图里有的东西：它**不**给引脚复用编号，也**不**给外设上限。
这两类事实由别的来源补：复用能力来自 ST 官方引脚数据（`tools/pin_check.py`），AF 编号来自
数据手册 Table 9（`devices/evidence/STM32F407VGTx.af-map.json`），芯片上限来自手册页码核对。
三方拼接时每一条都带来源；缺哪一条，对应判据就是 PENDING。

## 5. 七个可运行案例

一条命令跑完并核对预期：

```powershell
python tools/run_cases.py
```

结果写进 `cases/ACCEPTANCE.md`。当前九个案例：

| 案例 | 场景 | 预期 | 说明 |
| --- | --- | --- | --- |
| A 型号错配拦截 | 板子还停在 STM32F103C8T6，目标却声明为 STM32F407VGT6 | `FAIL` | 第一道判据直接阻断，时钟与体积两段标记「跳过」，不做无效计算 |
| B 全链路通过 | 换成 STM32F407VGT6，HSE 8MHz（沿用原板晶振），USB 占 PA11/PA12，CAN 改走 PB8/PB9（AF9，Table 9）；固件是 `examples/f407_minimal` 编出的真实 F407 产物，引脚表与约束一致 | `PASS` | 六道判据全绿：引脚占用/复用、固件适配、168MHz 时钟、500kbps 位时序（85.71%）、体积 448 B；AF 编号与芯片上限都有页码来源 |
| C 固件体积门禁 | Black Magic Probe 官方 native 固件（真实产品产物）放到 Blue Pill 的 64KB Flash 预算上 | `FAIL` | 实测 94,140 B，超出 28,604 B；体积门禁直接拦下，不允许进入烧录 |
| D 固件放得下 | 同板同预算，换成 ST 官方 CubeF1 GPIO_IOToggle 的真实构建产物 | `PENDING`（体积判据 `PASS`） | 实测 3,216 B，余量 62,320 B——同一个门禁对另一份固件说行，它不能只会说不 |
| E 真实工程作为旧硬件 | 旧硬件不是手写文件，而是从**真实立创 EDA 工程**导出的网表推导：主控 U5 = `STM32F407VET6TR`（100 脚）、X1 = 25MHz；目标声明同型号但未按手册核实 | `PENDING`（时钟 `PASS`） | 型号一致但无核实来源 → PENDING；时钟按 F407 族常数照算并通过；无 ELF，体积 PENDING |
| F 真实工程上的引脚占用冲突 | 同一块真板（U5 = STM32F407VET6TR，**PB8 = I2C1_SCL**）+ 上游真实固件（`1.ioc` 里 CAN1_RX 在 PD0）；约束提议把 CAN1_RX 挪到 PB8 | `FAIL` | 引脚判据：PB8 已被 I2C1_SCL 占用；固件判据：固件里 CAN1_RX 在 PD0、PB8 是 I2C1_SCL。这是本仓库第一次在真实工程上抓住「脚被占了」 |
| G 真实工程 + 真实固件的完整通过 | 同板同固件，CAN1 保持在 PD0/PD1；目标订货码按 DS8626 逐位核实；固件是上游工程经 GCC 移植编译出的真实 ELF | `PASS` | 六道判据全 PASS：引脚、固件、时钟、型号、来源、体积（20,508 B / 512 KB）。这是本仓库第一次在真实工程上给出完整 PASS |
| H 真实固件的 CAN 配置与约束不一致 | 同一块真板、同一份上游固件（`1.ioc`：**CAN 1 Mbps、BS1/BS2=3TQ、采样点 57.14%**），约束却把 CAN 目标写成 500 kbps | `FAIL` | 固件侧时钟/CAN 入判据后，门禁在真实文件上抓出「约束 500k / 固件 1M / 复算 1M」。旧版只看引脚，会放行 |
| I 板子改了，约束与固件都没跟上 | 由真实网表派生的 rev2（PA2/PA3 网络对调，**合成件**，`_provenance.kind=synthetic`），约束没有声明这次改动 | `FAIL` | 「旧板→新板变化」：变化的脚必须被 `pins_mapping` 声明（`target_pin` 或 `previous_pin`）。这是旧版六道判据看不见的一类 |

案例 B 的时钟输出（真实运行结果）：

```
源 HSE=8.000MHz → VCO 输入 1.000MHz → VCO 输出 336.000MHz → SYSCLK 168.000MHz
PCLK1 42.000MHz (APB1) / PCLK2 84.000MHz (APB2) / PLL48 48.000MHz
CAN 500000 bps @ 42.000MHz：prescaler=6 BS1=11 BS2=2 SJW=4 → 85.71% 采样点
```

在此之前它一直是 PENDING——数值全对，但器件常数没核对，拒绝担保。把 DS8626/RM0090 的原文逐条
核完（16 条证据写进 `source.verification`）并补上真实固件之后，**同一套代码给出 PASS**。
变的不是算法，是证据。

## 6. 目标与验收表

这张表回答"要解决什么、怎么判定做没做到、现在到哪一步"。没做到的也写出来——读者可以逐条自己核对，
不必相信结论。

| # | 目标 | 判定方式 | 当前结果 | 证据 |
| --- | --- | --- | --- | --- |
| 1 | 从真实 EDA 工程读出板级事实 | 把云端记录流还原成 `.eprj3`，由客户端导出网表，与云端原件逐字段对账（`--strict`） | 达成：177 元件 / 713 引脚 / 168 网络，结构差异 0、文本差异 0；5 页导出图逐像素一致 | `tools/epru2eprj3.py`、`tools/netlist_check.py`、[docs/FORMAT-NOTES.md](docs/FORMAT-NOTES.md) |
| 2 | 型号错配必须被拦住 | 目标型号与工程实际型号不一致即判 FAIL，并跳过后续计算 | 达成：案例 A 判 FAIL，时钟与体积两段标记跳过；真实工程上 `STM32F407VET6TR ≠ STM32F407VGT6` 由门禁自己抓出（记录见 [docs/DEVLOG.md](docs/DEVLOG.md)） | `tools/gate.py`、`cases/case_a/` |
| 3 | 时钟树重算 | PLL 反算 + 总线分频 + 上下限逐项核对；器件常数未核实时只出 PENDING | 达成：F407（16 条手册核对记录）与 F103（26 条）都已核实；案例 B 与 E 的时钟段 PASS。案例 C 与 D 的时钟段仍是 PENDING，因为这两个案例只验体积、约束里没填时钟 | `tools/clock_tree.py`、`devices/stm32f407vgt6.json`、`devices/stm32f103c8t6.json` |
| 4 | CAN 位时序重算 | 在给定 PCLK1 上反算 prescaler/BS1/BS2/SJW，按 87.5% 采样点排序 | 达成：F407 与 F103 的 CAN 常数都已核实；案例 B 为 500 kbps、采样点 85.71%（偏差 1.79%）。案例 C 与 D 同第 3 条 | `tools/clock_tree.py`、`cases/case_b_clock/` |
| 5 | 引脚复用能力有来源 | 逐条核对 ST 官方开放引脚数据；AF 编号取自数据手册 Table 9 并记录页码 | 部分达成：案例 B 用到的 4 个引脚（PA11/PA12/PB8/PB9）逐条有来源；其他引脚要按同样方式补 | `tools/pin_check.py`、`devices/evidence/` |
| 6 | 固件体积门禁 | 解析真实 ELF，按"只读段 + 已加载可写段"算 Flash/RAM 占用与余量，超预算判 FAIL | 达成：案例 C 实测 94,140 B，超预算 28,604 B 判 FAIL；案例 D 实测 3,216 B，余量 62,320 B 判 PASS | `tools/fw_size.py`、`cases/case_c_size/`、`cases/case_d_fit/` |
| 7 | 缺证据不得放行 | 缺输入或常数未核实时判 PENDING，且不得降级为 PASS | 达成：案例 E 型号一致但未核实 → PENDING，没有 ELF，体积段 → PENDING | `tools/gate.py`、`cases/case_e_real_project/` |
| 8 | 结论可复现 | 一条命令跑完单元测试与全部案例，逐案比对预期判决 | 达成：106 项测试通过，9/9 案例的实际判决与预期一致 | `tools/verify.py`、`cases/ACCEPTANCE.md` |
| 9 | 模型不参与计算 | 判决字段与退出码只来自 `tools/gate.py`；模型只能读工具输出 | 达成：`tools/migrate.py` 的总判决取自门禁结果，模型输出不进 verdict | `tools/migrate.py`、`tools/model_router.py` |
| 10 | 两家模型都真的被调用过 | 每次调用落盘：请求与响应全文、用量、耗时、prompt 的 SHA-256 | 达成：`runs/` 下有 DeepSeek 与 MiniMax 的逐次记录 | `runs/`、[docs/PARALLEL.md](docs/PARALLEL.md) |
| 11 | 真实工程完整 PASS | 真实立创工程 + 上游真实固件 + 订货码核实 + 真实 ELF，六道判据全 PASS | 达成：案例 G PASS；ELF 20,508 B / 512 KB；型号按 DS8626 Table 1 / Table 99 逐位核实 | `cases/case_g_real_hold/`、`hardware/epoch20/` |

## 7. 双模型分工（DeepSeek + MiniMax）

`tools/model_router.py` 是一张写死的角色表，不是配置文件：

| 角色 | 厂商 | 模型 | 职责 |
| --- | --- | --- | --- |
| `architect` | DeepSeek | deepseek-flash | 读约束与判定，产出迁移方案（严格 JSON） |
| `runner` | MiniMax | MiniMax-M4 | 走工具调用循环，逐项核实，再写结论 |

`tools/migrate.py` 把它们串起来：确定性判定 → architect 出方案 → runner 调工具核实并汇总 → 四段式报告。
判决字段永远来自 `gate.py`，模型输出进不了 verdict。

两种活互不依赖时，还可以让它们**并行**跑：`tools/agent_fanout.py` 按 plan 把子任务分给两个模型，
各带自己的工具、各自落盘。本机实测同一组任务并行 9.8 s、顺序 17.4 s。用法与产物见
[docs/PARALLEL.md](docs/PARALLEL.md)。

一次真实运行的记录（`runs/` 下逐次可查）：

```
runs/<时间戳>-<标签>/
  run.json          这次跑的命令、时间、输入路径
  llm/0001-deepseek.json   请求全文、响应全文、用量、耗时、prompt SHA-256
  llm/0002-minimax.json    …
  events.jsonl      工具调用与判定流水
  REPORT.md         判决 → 方案 → 执行记录 → 复现命令
```

**为什么不用 `dsh-model-router`**：0.1.1 在本机 DSH 上会打断子代理委派，且不提供 MiniMax 路由
（见第 11 节）。与其等插件修好，不如把路由做进流程——顺便让"哪一步用哪家模型"变成可 diff 的代码。

## 8. 它还是一个 DSH Agent（内核不绑 harness）

仓库自带 skill：`.dsh/skills/lceda-migration-gate/SKILL.md`。任何在这个目录启动的 DSH 会话都能直接调用它，
里面写了什么时候该跑、什么时候该拒绝、以及三条不许破的规矩。

门禁本体是 `python tools/gate.py`（只用标准库），不依赖任何 harness：CI、Codex 或别的 agent
调同一条命令，判决与退出码不变。DSH 只是其中一种驱动方式。

DSH 侧的模型授权细节（为什么"已经在跑的会话"加不进 MiniMax、新会话怎么授权）写在这里：
[docs/DSH-INTEGRATION.md](docs/DSH-INTEGRATION.md)。

## 9. 复现

### 9.1 环境与安装

| 依赖 | 是否必需 | 说明 |
| --- | --- | --- |
| Python | 必需 | 本仓库在 3.10.8 上实测，其他版本未验证 |
| pytest | 跑测试时必需 | `python -m pip install pytest`；`tools/` 下的工具只用标准库 |
| `DEEPSEEK_API_KEY`、`MINIMAX_CN_API_KEY` | 否 | 只有带模型的流程需要（`tools/migrate.py`、`tools/agent_fanout.py`、`verify.py` 的第三段）；不设也能跑完全部确定性判据 |
| 嘉立创 EDA 专业版客户端 | 否 | 只有读取 `.eprj3`、导出网表那条链路需要（实测 v4.1.126）；九个案例不需要 |
| ARM 交叉工具链 | 否 | 只有重新构建案例固件时需要，见 [docs/BUILD.md](docs/BUILD.md) |

```powershell
git clone https://github.com/ShellyTse1232/lceda-migration-gate.git
cd lceda-migration-gate
python -m pip install pytest
python tools/verify.py --skip-models
```

最后一条命令依次跑单元测试与九个案例，把结果写进 `cases/ACCEPTANCE.md`，并逐案核对实际判决与
预期是否一致；全部一致时退出码为 0。

### 9.2 验证整个仓库

```powershell
# 一条命令验证整个仓库：单元测试 → 案例验收 → 双厂商连通性
python tools/verify.py

# 只跑确定性部分（不需要任何密钥，CI 友好）
python tools/verify.py --skip-models
```

### 9.3 单项

```powershell
python tools/gate.py --constraints cases/case_b_clock/constraints.json --old cases/case_b_clock/old_device.json
python tools/clock_tree.py --constraints cases/case_b_clock/constraints.json
python tools/migrate.py --constraints cases/case_b_clock/constraints.json --old cases/case_b_clock/old_device.json --run runs
python tools/eda_import.py --sch hardware/easyduino/STM32F103_Bluepill.kicad_sch --out /tmp/design.json
```

### 9.4 退出码与编码

退出码：`PASS=0 / FAIL=1 / PENDING=2`。Windows 控制台若中文乱码，先 `chcp 65001`。

## 10. 已知限制（不藏着）

1. **两个器件的芯片上限都已核实，但案例 C/D 的时钟判据仍是 PENDING。** F407 有 16 条、F103 有 26 条
   带页码的核对记录；案例 C/D 的时钟段为 PENDING 不是因为缺器件常数，而是这两个案例只验体积，
   约束文件里把时钟段留空了（不影响体积判据）。要给它们出时钟判决，需要补一份 F103 的时钟约束。
2. **F103 与 F407 的 PLL 结构不同，映射靠约定。** `clock_tree` 用的是「输入分频 × 倍频 ÷ 输出分频」
   通用模型；F103 上 m = PLLXTPRE、n = PLLMUL、p = 1、q 不适用。两条边界写在
   `devices/stm32f103c8t6.json` 的 `source.design_notes.model_fit`：HSI 作 PLL 源时必须配 m=2（硬件固定先除 2），
   以及不要填 q（F103 的 USB 时钟走 USBPRE 的 /1 或 /1.5，工具只支持整数分频）。
3. **栈与堆**：链接脚本若把它们预留成段（`.stack`、`._user_heap_stack` 等），`fw_size` 会测出来并单独报告；
   没有预留段时才算测不到，需要在 `memory_budget` 里单独给预算。
4. **KiCad 解析只处理单张图内的连接**。层次化设计的跨 sheet 网络（通过 sheet pin）尚未解析；
   本仓库导入的 Blue Pill 是单图，128 条导线 + 89 个标签全部解析成功。
5. **AF 映射只覆盖用到的引脚。** `devices/evidence/STM32F407VGTx.af-map.json` 只收录
   PA11/PA12/PB8/PB9 四行的 Table 9 原文；要别的脚，得按同样方式抽取并记录页码。
6. **器件证据清单见 [docs/DEVICE-VERIFICATION.md](docs/DEVICE-VERIFICATION.md)**：哪些常数已有官方数据、哪些还缺、怎么补。
7. **工具链不进仓库。** 本地构建链路（xPack GCC 15.2.1 + ST 官方示例）已实测跑通，
   步骤与踩坑记录在 [docs/BUILD.md](docs/BUILD.md)；案例 D 就是这条链路编出来的 ELF。
8. **立创 EDA 的 `up` 字段在本地工程里不生效。** 打开 `.eprj3` 会把客户端运行模式切到
   half-offline（`online` 不能作为 `mode switch` 的目标）。已登录窗口保留登录态，
   但该模式下**新建的会话是匿名占位身份**。实测该模式读取端不做翻转，重建件必须按云端
   Y 向下坐标写（`--flip-mode off`），5 页 PNG 逐像素一致。
   详见 [docs/FORMAT-NOTES.md](docs/FORMAT-NOTES.md) 第三节。
9. **器件容量有两条来源，级别不同。** F407 的容量取自 DS8626 原文（订货码 `E = 512 Kbytes`，
   p.185；SRAM 192 Kbytes，p.21，引文与页码写进 `devices/stm32f407vet6.json`）；
   立创器件库对 `C5269943` 未返回 description，因此没有采用库数据。
10. **引脚判据的边界。** 复用能力只对 F407 有 ST 官方引脚数据；目标是 F103 时这一步 PENDING。`constraints.board_pins` 只收录判定用到的目标脚；**网表 diff 需要完整旧板表**，所以「旧板→新板变化」用的是 `old_device.board_pins`（`tools/enet_facts.py` 生成）。
11. **固件适配性只认已支持的声明形态。** `.ioc` 的引脚、`RCC.*`、`CAN1.*`，以及 C 固件的引脚表、`RCC_PLLCFGR` 赋值、`cfgr` 位段写入都能抽；从其它形态里自动抽取不在范围内，抽不到就是 PENDING。
12. **旧板新鲜度靠 `enet_sha256`。** 手写的旧硬件描述必须显式声明 `old_device._provenance.kind = synthetic`；真实工程必须与 `constraints.old_source.enet_sha256` 对齐，对不上判 FAIL。
13. **触发器是可选的。** `.githooks/pre-commit` 与 `run.ps1` 已提供；`core.hooksPath` 需要执行一次 `tools/install_hooks.ps1`（本机已设置）；CI 见 `.github/workflows/verify.yml`。
14. **案例 G 的 ELF 是 GCC 移植，不是作者 MDK 产物。** 编译清单取自上游 `uvprojx`，startup 与链接脚本换成 GCC 版；没有上板。型号核实的是订货码字符串（DS8626），不是芯片丝印。
15. **固件侧时钟/CAN 只认能抽到的声明。** 抽不到时钟配置、而约束声明了时钟 → PENDING（不猜）；C 固件不声明 HSE（板级事实），这一项不比。`.ioc` 的派生频率必须能被 HSE/M/N/P 复算出来，否则判「.ioc 自相矛盾」——案例 G 就是这么自证一遍的。
16. **固件没声明 CAN 时只作提示。** 没启用 CAN 不等于参数不匹配，报告写明「未比对」，不当作匹配证据。采样点只有约束显式填写 `sample_point_pct` 才判（容差 2.5 个百分点）；87.5% 是 CiA 惯例，不是硬限。
17. **「旧板→新板变化」需要完整旧板事实。** 没有 `--new` 时迁移结论恒为 PENDING（只校验约束方案）；合成新板（`synthetic`）可用于证伪，报告会标注「结论只对这份合成事实成立」。**案例 I 的 rev2 是合成件**，不是真实改版工程。
18. **中断 / DMA / 外设实例映射不在判据内。** 换主控后 IRQn 与 DMA 通道会变，这一类还没有带页码的数据源；需要按 RM 的表逐条录入，见 `PLAN.local.md` §十五 N4-1。

## 11. 依赖核查结论（实测，不是推断）

| 依赖 | 结论 |
| --- | --- |
| `dsh-embedded-kit` | DSH 插件存在（本机实测 0.2.1，提供 8 个工具）。本仓库不依赖它：`tools/clock_tree.py` 与 `tools/fw_size.py` 是自带的纯标准库实现并带测试，不装插件也能复现全部案例。 |
| 读嘉立创工程的方式 | 没有采用第三方插件，直接调用嘉立创 EDA 专业版客户端自带的 CLI 读工程、导出网表；`tools/eda_import.py` 的 KiCad 解析只作为保留样例，不是主路径。 |
| `dsh-model-router` | 0.1.1 可装但启用后打断子代理委派，且不提供 MiniMax 路由；已由 `tools/model_router.py` 取代。 |
| 立创 EDA 工程获取 | 客户端 v4.1.126 已安装并可用。云端工程不直接给本地文件夹：本仓库把云端记录流 `.epru` 还原成 `.eprj3`（`tools/epru2eprj3.py`），再由客户端导出网表逐字段对账。 |

## 12. 目录

```
tools/            确定性工具 + 路由 + 编排 + 并行执行 + 验收 + 立创工程链路
devices/          器件常数（带来源与 verified 开关）+ ST 官方引脚数据
hardware/         导入的真实开源硬件工程（含许可证与出处）
cases/            九个案例 + 自动生成的验收表
plans/            双模型并行任务计划
runs/             带模型运行的可复现记录
examples/         最小 F407 固件源码（案例 B 的产物由它编出）
docs/             DSH 集成 / 本地构建 / 器件证据 / 并行子任务 / 格式实测 / 开发日志
.dsh/skills/      项目自带 skill
```