# 开发日志

> 按日期倒序。只写**做成了什么、拿什么证明、还差什么**。

---

## 2026-12-11 · 七道判据：固件侧时钟/CAN 与旧板→新板变化

### 做了什么

- **固件侧不再只读引脚。** `tools/fw_pins.py` 现在从 `.ioc` 抽 `RCC.*`（HSE / PLLM/N/Q / APB 分频 /
  派生频率）与 `CAN1.*`（Prescaler / BS1 / BS2 / CalculateBaudRate），从 C 固件抽 `RCC_PLLCFGR` 位段与
  `cfgr |=` 写；`gate.py` 做三方对账（约束 vs 固件 vs 复算），并检查 `.ioc` 的派生频率能不能被
  HSE/M/N/P 复算出来。
- **新增第七道判据「旧板→新板变化」。** `--new` 接 `enet_facts.py` 生成的 `new_board.json`；
  旧板→新板网络 diff 里变化的脚必须被 `pins_mapping` 声明（`target_pin` 或 `previous_pin`），
  新板网络必须与 `board_net` 一致。没有 `--new` 时这条不执行，报告写明「迁移结论 PENDING」。
- `tools/enet_facts.py` 现在输出完整 `board_pins`（引脚→网络），并支持 `--provenance project|synthetic`。
- 契约清理：删 `elapsed_electrical`；`previous_pin` / `change_kind` 真正被用上。
- CI：`.github/workflows/verify.yml`（确定性部分 + 判决表进 job summary）。

### 案例变化

- **案例 G 的约束从 500 kbps 改为 1 Mbps。** 500k 与上游固件（`1.ioc`：1 Mbps、BS1/BS2=3TQ、
  采样点 57.14%）对不上；改后 G 仍是 PASS。**这不是为了让案例变绿：旧值本身就是门禁抓出来的一个不一致。**
- **案例 H**：同一份真实固件 + 500 kbps 约束 → `固件适配性` FAIL（约束 500k / 固件 1M / 复算 1M 并列）。
- **案例 I**：合成 rev2（真实网表 PA2/PA3 网络对调）→ `旧板→新板变化` FAIL（板子改了、约束没声明）。
  rev2 是合成件，`_provenance.kind=synthetic`，报告写明结论只对合成事实成立。

### 为什么 N4 没做

中断/DMA 判据需要 IRQn 表与 RM0090 的 DMA 请求表逐条录入并带页码；没有这两张表，判据只能恒 PENDING
或靠编——两者都违反本仓库的规矩。所以这一条**明确不做**，理由与所需数据写在 `PLAN.local.md` §十五 N4-1。

### 验证

- `python tools/verify.py --skip-models`：106 项测试 + 9 案例，逐案判决与 `case.json` 一致，exit 0。

---

## 2026-12-11 · 改名：`dsh-migration-gate` → `lceda-migration-gate`

### 为什么改（含两次自我更正）

- **只动两个词：`dsh` → `lceda`，其余保持原意。** `dsh-` 把确定性内核说成某个 harness 的附庸
  （`gate.py` 纯标准库，DSH / Codex / CI 都能驱动）；补上「立创」是因为输入就是立创 EDA 工程，
  顺手消掉「这是 KiCad 项目」的误读——README §4 的历史样例已经让读者误读过一次。
- 中文全名保持原意：「软硬件约束迁移门禁」。六道判据的共性就是「约束在软硬件两侧是否一致」：
  型号与旧板快照是迁移的**输入校验**，引脚/固件/时钟/体积是迁移的**结果校验**。
- 更正 1（当次）：初稿写过「型号、来源两道跟迁移无关」→ 说过头，它们是迁移的输入校验。
- 更正 2（当次）：中途把 slug 取成 `lceda-revision-gate`（改版）→ 不贴切。中文名说「迁移」、
  slug 说「改版」，两层各说一件事；项目也没有因此多出「改版」能力。slug 与中文名必须是同一个词：
  `lceda-migration-gate`。

### 改了什么

- 仓库名 / skill 名：`migration-gate` → `lceda-migration-gate`（目录 `.dsh/skills/lceda-migration-gate/`）。
- README 标题下并列中文全名「立创 EDA 软硬件约束迁移门禁」，SKILL 标题用同名；§8 补一句内核不绑
  harness、§9 的 clone 命令；`docs/DSH-INTEGRATION.md` §1；`tools/gate.py` 与 `tools/agent_fanout.py`
  的 description；`tools/netlist_check.py` 与 `docs/FORMAT-NOTES.md` 的注释。
- 硬编码绝对路径改成从 `__file__` 推导：`hardware/epoch20/firmware/build-src/build_epoch.py`
  （`REPO = HERE.parents[3]`）、`research/eda/parse_pins.py`（`os.path.dirname(__file__)`）；
  `research/toolchain/build.py` 只是注释。目录以后再改不会断。
- 本地目录同日改名：`D:\EDA\dsh-migration-gate` → `D:\EDA\lceda-migration-gate`。DSH 进程持有项目根目录
  期间 `Rename-Item` 被拒（子目录可改、根目录 `access denied`）；DSH 重启后其工作目录不再是项目根，
  改名一次成功。**应用自己占着的根目录，只能在应用之外/重启之间改**——这条对任何自举式工具都成立。

### 没改什么（也不能改）

- `runs/**`：双厂商请求响应、用量、prompt SHA-256、时间戳，是证据，不是文案。
- 本文件旧条目与 git 历史：改名不追改过去，只追加这一条。

### 验证

- `python tools/verify.py --skip-models`：92 项测试 + 7 案例，逐案判决与改名前一致，exit 0。

---

## 2026-12-11 · 真实工程第一次完整 PASS：案例 G

### 做了什么

- 把上游 EPOCH-20 的 CubeMX + MDK 工程用仓库自带的 xPack GCC 移植编译（清单/宏/包含路径取自
  上游 `1.uvprojx`；startup 换成 CMSIS 的 GCC 版，链接脚本 512 KB / 128 KB），产出真实 ELF。
  构建脚本与链接脚本随仓库放在 `hardware/epoch20/firmware/build/`。
- 型号 `STM32F407VET6TR` 按 DS8626 Rev 8 逐位核实：Table 1 p.2（器件在列）、Table 99 p.185
  （V=100 pins、E=512 KB、T=LQFP、6=−40..85 °C、TR=tape and reel），`verified=true`。
- 案例 G 从 PENDING 改为 PASS：六道判据全 PASS（型号 / 旧板来源 / 引脚 / 固件 / 时钟 / 体积）。

### 拿什么证明

- `python tools/verify.py --skip-models`：92 项测试通过，7/7 案例与预期一致，案例 G 实际 `PASS`。
- ELF：`hardware/epoch20/firmware/epoch_main.elf`，SHA-256
  `8e9d0742769b8694402d0cb6ab9f3cd7263b121bbd6d64041bd3b59a981c52a5`；
  Flash 20,508 B / 512 KB，RAM 9,984 B（含链接脚本预留 1,536 B 栈堆）。
- 门禁输出：型号、来源、引脚、固件、时钟、体积六段全 `PASS`。

### 还差什么

- 这是 GCC 移植，不是作者 MDK-ARM 二进制的复现；体积与指令不可能逐字节一致。**没有上板**。
- 型号核实的是订货码字符串，不是板子上芯片的丝印（没有实物）。
- 门禁仍不判「已声明的 CAN 采样点是否合规」：作者 6/3/3 的配置采样点是 57.14%，门禁只问
  「有没有更接近 87.5% 的方案」和「波特率是否自洽」，不会拦这条。
- `.init_array` / `.fini_array` 带可写标志，`fw_size` 把这 8 字节同时计入 Flash 与 RAM，
  会报一条「未登记区域」告警；是 newlib 常见现象，不影响判决。

---

## 2026-12-11 · 判定层补齐：旧板来源、引脚占用、固件适配

### 做了什么

- `gate.py` 从三道判据扩到六道：型号 → 旧板事实来源 → 引脚占用与复用 → 固件适配性 → 时钟/CAN → 体积。
- 新增 `tools/fw_pins.py`：从 CubeMX `.ioc` 或固件 C 引脚表提取「信号↔引脚」，提取不到就报错，不猜。
- 新增案例 F（真实工程上把 CAN1_RX 挪到 PB8 → 引脚 FAIL、固件 FAIL）与案例 G（CAN1 保持 PD0/PD1 → 引脚、固件、时钟 PASS，总判决 PENDING）。
- 新增 `.githooks/pre-commit` 与 `run.ps1`；本机已设 `core.hooksPath=.githooks`，提交前会跑确定性验证。

### 拿什么证明

- 92 项测试通过；7/7 案例与预期一致（`python tools/verify.py --skip-models`）。
- 案例 F 的判决（真实网表 + 上游真实固件）：

```
[FAIL] 引脚占用与复用 —— PB8 在旧板上接的是 I2C1_SCL，本次要接 CAN1_RX（期望网络 CAN_1_RX）
[FAIL] 固件适配性 —— 固件把 CAN1_RX 配在 PD0，约束声明在 PB8；固件把 PB8 配成 I2C1_SCL
```

- 案例 G 的对应判据全部 PASS，但总判决仍是 PENDING——因为型号未核实、没有 ELF。

### 还差什么

- 真实工程仍无完整 PASS：缺 EPOCH-20 固件的构建产物（ELF），VET6TR 未按手册核实。
- F103 没有 ST 官方引脚数据，引脚判据对 F103 只到 PENDING。
- 固件适配性只支持 `.ioc` 与 C 引脚表两种声明形态；其它固件形态未覆盖。
- `board_pins` 只收录判定用到的目标脚，不是整板引脚表。

---

## 2026-12-11 · F103 的时钟与 CAN 常数补齐；两家模型换成指定版本

### 做了什么

**F103C8T6 的 clock / can 段已录入**（`devices/stm32f103c8t6.json`），26 条核对记录，每条带文档、页码与原文引文。
两份手册这次直接从 ST 官网下载：DS5319 Rev 20（2025-07，114 页）与 RM0008 Rev 21（2021-02，1136 页）。
页码一律取页眉的 `N/总页数`；核对方法与逐条出处见 [docs/DEVICE-VERIFICATION.md](docs/DEVICE-VERIFICATION.md)。

顺带补了 SRAM 区域（20 KB @0x2000 0000，RM0008 p.53 + DS5319 p.1/p.34），
所以案例 C 里「3 个段落无法归区」的告警消失了。

**模型换成指定的两个版本**：`architect` → `deepseek-flash`，`runner` → `MiniMax-M4`。
改之前 DeepSeek 侧请求的是 `deepseek-chat`、接口返回 `deepseek-flash`，请求名与返回名不一致；
现在两边请求名与返回名一致。

### 拿什么证明

模型连通性（`python tools/model_router.py --check`，2026-12-11 实跑）：

| 厂商 | 请求模型 | 返回模型 | 结果 | 耗时 |
| --- | --- | --- | --- | --- |
| DeepSeek | `deepseek-flash` | `deepseek-flash` | `PONG` | 409 ms |
| MiniMax | `MiniMax-M4` | `MiniMax-M4` | `PONG` | 817 ms |

F103 时钟门禁用三组临时约束实跑（约束文件在系统临时目录，没有入库）：

| 输入 | 判决 | 关键读数 |
| --- | --- | --- |
| HSE 8 MHz，m=1、n=9、p=1，AHB /1、APB1 /2、APB2 /1 | **PASS** | SYSCLK 72 / PCLK1 36 / PCLK2 72 MHz，全部贴着上限；CAN 500 kbps 采样点 87.5% |
| HSE 8 MHz，m=1、n=16、p=1 | **FAIL** | 128 MHz，6 项越界（PLL 输出、SYSCLK、HCLK、PCLK1、PCLK2、CAN 时钟） |
| HSI 8 MHz，m=2、n=16、p=1 | **PASS** | 64 MHz，与 RM0008 p.93「HSI 作 PLL 输入时系统时钟最高 64 MHz」一致 |

全量验证：77 项测试通过，5/5 案例与预期一致（`python tools/verify.py --skip-models`）。
**案例判决没有变化**——案例 C/D 的时钟段仍是 PENDING，但原因从「器件文件没有 clock 段」
变成了「约束里没填时钟」，后者才是真原因。

### 还差什么

- 案例 C/D 要出时钟判决，得补一份 F103 的时钟约束；这两个案例的设计意图是只验体积，所以没动。
- F103 的引脚复用能力与 AF 编号仍未录入（现有案例不做引脚判定）。
- **F103 与 F407 的 PLL 结构不同，映射靠约定**：`clock_tree` 用的是「输入分频 × 倍频 ÷ 输出分频」，
  F103 上 m = PLLXTPRE、n = PLLMUL、p = 1、q 不适用。两条边界写在器件文件的
  `source.design_notes.model_fit`：HSI 作 PLL 源时必须配 m=2（硬件固定先除 2，工具拦不住 m=1）；
  不要填 q（F103 的 USB 时钟走 USBPRE 的 /1 或 /1.5，工具只支持整数分频，填了会误判）。
- 工具输出里的「PLL VCO 输入 / 输出」是 F4 的叫法；在 F103 上对应数据手册的 fPLL_IN / fPLL_OUT，算术一致。

---

## 2026-12-08 · 更正：打开本地工程会把整个客户端切到 half-offline

文档里原先写着「本机是 online 模式」，**这句是错的**。实测：

| 时刻 | mode |
| --- | --- |
| 打开本地 `.eprj3` 前 | `ONLINE` |
| 打开之后 | `HALF_OFFLINE` |
| 关闭该会话之后 | `HALF_OFFLINE`（不回退） |

CLI 文档也写明：`online` 不能作为 `mode switch` 的目标，只有重新登录才会回到 online；
`eda` 命名空间里也**没有** login 类接口（`doc api --search login` 返回 0）。

**影响**：之前那组像素实验，实际是在 half-offline 下做的。这恰好是 eprj3 本地工程的
正式使用模式，所以结论不变；但"offline 未验证"那句作废——**测的就是它**。

已更正 `README.md` 第 10 节第 7 条与 `docs/FORMAT-NOTES.md` 第三节。

**运维含义**：本地工程与云端在线是两种运行模式。切到 half-offline 后，**新建会话**拿到的是
匿名占位身份（`username: "LCSC"`），而**已登录的窗口保留自己的登录态**——不会把人踢下线。
回 online 需要重新登录，且没有可脚本化的入口（`mode switch` 不接受 `online`）。

---

## 2026-12-08 · 结案：「网格灰度差」是复现方法问题，5/5 逐像素一致

之前留了个尾巴：POWER / MCU 两页 `mean|Δ灰|≈12`，原因没定位。这次查清了。

**排查路径**（每一步都排除了一个假设）：

1. 网格线位置：整页 113 条线的质心**逐条重合**，步距 9.9995 px 两边一致 → 不是缩放、不是错位。
2. 像素值：POWER 云端 211 / 本地 245；MCU 云端 245 / 本地 211 —— **两页的值正好互换**。
3. 这个"互换"指向状态而非数据：两页在各次导出里恰好各当了"当前激活页"。

**根因**：导出 PNG 时，**当前激活的图页网格画得更淡（245），其余页是 211**。
云端会话当时激活 MCU，我导出时默认打开第一页 POWER，于是每次各有一页被记成"异常"。

**验证**：两边都激活 MCU 再导出 → IO / MCU / Protection **差异像素 0**；
POWER / SIGNAL 各约 1990 px，全部落在标题栏工程名那一行。
把工程名也对齐（`--name "EPOCH-20 rev1（克隆自 buff_x）"`）后重新导出：

**5/5 页逐像素完全一致，差异像素 0。**

**教训**：对比两次渲染时，当前激活页和工程名都是会改像素的变量。不固定它们，
就会把状态差异误判成数据差异——这正是之前那条"未解决"的来源。

---

## 2026-12-08 · 证据审计：把「抄来的」和「验过的」分开

案例 E 的 `constraints.json` 是从案例 B 复制后改的。复制这件事本身没问题，
问题是**改漏了四处**，每一处都会让读者以为那是本工程的事实：

| 位置 | 写着什么 | 实际是什么 |
| --- | --- | --- |
| `target_mcu_model` | `title`/`lcsc`/`family` 还是 VGT6 与 C12345 | 本工程是 VET6TR，LCSC C5269943 |
| `clock_requirements.source` | `hardware/easyduino/…kicad_sch` | 与本工程无关，那是另一块板子 |
| `hse_hz` | 8 MHz | 本工程晶振是 **25 MHz**（网表 X1） |
| `pins_mapping` | 4 条 `verified: true`，带手册页码 | 那些是案例 B 的目标引脚，不是本工程的 |

其中 HSE 那条最要命：错的输入照样能算出一个「PASS」，但那个 PASS 说的是别的板子。

**修正后**：

- 型号与 LCSC 按网表填；`verified` 一律 `false`，并写明「来自网表、未按手册核实」。
- `hse_hz` 改为 25 MHz，PLL 取 25/336/2/7（目标设定），`clock_requirements.source`
  指向 `old_device.json` 的 X1。
- `pins_mapping` 清空（本案例不做引脚迁移判定），`memory_budget` 置空。
- 判决不变仍为 `PENDING`，但现在是**因为该 PENDING 而 PENDING**：
  型号未核实；时钟按 25 MHz 算出 SYSCLK 168 / PCLK1 42 / PCLK2 84 MHz，PASS。

器件文件同步补了两处说明：`identity.description` 标注为**摘要而非手册原文**；
`source.inherited_from` 明说 clock/can 的 16 条核对记录**继承自 VGT6、未重新核对**，
容量部分才是本次按 DS8626 p.185 / p.21 核对过的。

### 顺带核过的既有声明

| 声明 | 核对结果 |
| --- | --- |
| vgt6 有 16 条证据、每条带 quote+page | 16 条，全部带页码与引文 ✅ |
| 案例 B 体积 352 B | 实测 352 B ✅ |
| 案例 C 94,140 B、超 28,604 B | 实测 94,140 B，容量 65,536 B ✅ |
| 案例 D 3,216 B、余量 62,320 B | 实测 3,216 B，余量 62,320 B ✅ |
| 并行 9.8 s / 顺序 17.4 s | run 记录 `elapsed_ms` = 9812 / 17376 ✅ |
| ST 数据手册链接可用 | HTTP 200，`application/pdf` ✅ |

---

## 2026-12-07 · 端到端接通：真实工程 → 网表 → 硬件事实 → 门禁

### 做了什么

补上最后一段桥：`tools/enet_facts.py`（网表 → 门禁认识的 `old_device.json`），
配套 `tests/test_enet_facts.py`（8 个用例）。

现在整条链路是：

```
.epru 记录流
  └─ tools/epru2eprj3.py ──► .eprj3 工程
        └─ 客户端 open ──► tools/netlist_check.py export ──► .enet
              └─ tools/enet_facts.py ──► old_device.json
                    └─ tools/gate.py ──► PASS / FAIL / PENDING
```

### 实跑（两种判决都验证了）

| 输入 | 结果 | 退出码 |
| --- | --- | --- |
| 目标 `STM32F407VGT6`（case_b_clock） | **FAIL** 型号错配：`STM32F407VET6TR ≠ STM32F407VGT6`，下游全部跳过 | 1 |
| 目标 `STM32F407VET6TR`，`verified=false` | **PENDING** 型号一致但未核实；时钟 **PASS**（SYSCLK 168 / PCLK1 42 / PCLK2 84 MHz） | 2 |

第一条值得单独说：**VGT6/VET6 这个错配此前一直靠人工记录，现在是门禁自己抓到的**，
不是人肉比对出来的。这条链路第一次证明了它的用途。

### 踩的坑

- **晶体识别第一版是错的**：用"任何 prop 含 MHz"去认晶体，把磁珠的 `@100MHz`、
  芯片简介里的 `168 MHz` 全算了进去，输出 12 条假晶体。收紧为
  「位号 X/Y 开头」+「值形如 `25MHz`」两条同时成立，才只剩 X1 一条。

### 已知缺口（量体积前必须补）

- `devices/stm32f407vet6.json` 还不存在。现在跑门禁借的是 `stm32f407vgt6.json`，
  它是 **1 MB Flash**，而真实工程是 **512 KB**。当前没有 ELF，体积环节是 PENDING，
  容量没被用到；一旦开始量体积，这就是个会给出**错误余量**的隐患。
  需要按 DS8626 核实后新建该文件，不能拿 VGT6 改个数字了事。

### 现状

- 全量测试：**77 passed**。

---

## 2026-12-07 · 网表等价验收：把它变成一条命令

### 目标

上一轮口头说过"网表一致"，但那是一次性比对。这轮把它变成仓库里能重跑的验收。

### 新增

- `tools/netlist_check.py`：`export`（从会话导出 `.enet`）+ `compare`（对账并给 PASS/FAIL）
- `tools/eda_js/export_netlist.js`：在客户端里跑的一段导出代码
- `tests/test_netlist_check.py`：10 个用例，覆盖网络改动、缺元件、缺引脚、身份字段、
  编码伪影、strict 模式

### 结果（云端原件 vs 重建件）

```
元件 177 / 引脚 713 / 网络 168   —— 两侧完全相同
差异：结构 0 / 文本 0（编码伪影 0）
结论：PASS（--strict 也是 PASS）
```

### 两个踩到的坑（都会让人得出错误结论）

1. **CLI 的文本通道会改写中文**。上一轮那 3 个 `U+FFFD` 不是源数据的问题，
   是网表文本经过 PowerShell 管道时被终端编码弄坏的。改成返回 base64 后消失。
   —— 教训：跨进程传含中文的观测值时，不要走文本通道。
2. **`getNetlistFile` 的类型不是枚举名**。传 `'JLCEDA_PRO'` 返回 `undefined`，
   实际要传 `'JLCEDA'`。这种"不报错只返回 undefined"的接口必须逐个试。

### 判定口径（写进脚本，不靠人看）

- 剔除 `projectId`（必然不同）。
- 结构性差异：元件集合、引脚集合、引脚→网络、器件身份字段（位号/器件/符号/封装）。
- 文本差异：其余 props 取值；若一侧含替换符、另一侧正常且能按通配匹配 → 记为编码伪影，
  默认不判失败，`--strict` 下判失败。

### 现状

- 全量测试：**69 passed**。
- 复现命令见 `docs/FORMAT-NOTES.md` 第九节。

---

## 2026-12-07 · 像素级验收：读取端不翻转，`--flip-mode off` 才是对的

### 起因

上一轮把 `.epru → .eprj3` 跑通了，但"画得对不对"只有间接证据。这次用客户端自己的
渲染结果做逐像素比对，把这个洞补上。

### 做法

1. 云端原工程会话（`EPOCH-20 rev1`）导出 5 张图页：
   `eda.sch_ManufactureData.getPngFile()` → `schematic.zip`。
2. 重建工程同法导出，逐页 `np` 比对。
3. 卡了几次才发现：**`getPngFile` 要求先激活文档**。没有当前文档时它不报错、直接挂住
   （120s / 240s / 600s 都等过）。正确姿势是
   `openDocument(uuid)` → `waitForDocumentReady`（且要加超时兜底，文档已就绪时它可能永不 resolve）。

### 结果

同源数据、三种写法，与云端原图的结构差异像素占比：

| 模式 | POWER | MCU | SIGNAL | IO | Protection |
| --- | --- | --- | --- | --- | --- |
| `up` | 40.5% | 54.5% | 45.2% | 43.6% | 41.8% |
| `negate` | 40.5% | 54.5% | 45.2% | 43.6% | 41.8% |
| `off` | **0.18%** | **0.13%** | **0.12%** | **0.000%** | **0.000%** |

IO 与 Protection 在 `off` 下**逐像素完全一致**。

### 结论（与官方格式参考冲突，以实测为准）

- 读取端**完全忽略 `up` 字段**：`up` 与 `negate` 的渲染结果一模一样。
- 按格式参考取反后再写盘，会让整页**上下镜像**——这就是之前看到的镜像图。
- 直接写云端 Y 向下坐标（`off`）才与云端一致。工具默认已改为 `off`。
- 风险边界：本机 `online` 模式不可切换，**offline / half-offline 下是否翻转未验证**。
  换模式前必须重跑这个实验。

### 顺带修掉的两个真问题

- **内嵌类型串了**：引用闭包是传递的，`DEVICE` 同时指向 SYMBOL 和 FOOTPRINT，
  结果 `.esch2` 里被塞进了 FOOTPRINT、`.epcb2` 里被塞进了 SYMBOL。
  改成按宿主类型白名单后，外部校验从 **3/6 通过提升到 5/6**。
- **`.evar`**：官方模板是 0 字节空文件，已补（不含任何语义）。
  `.ecfg` 仍不生成——模板里是真实 RULE 行（铜厚/线宽），套模板等于替用户定设计规则。

### 仍未解决（截至当时；两条均已在 2026-12-08 条目中查清）

- POWER / MCU 两页有 mean|Δ灰|≈12 的网格灰度差（结构差仅 0.1%–0.2%）。
  两页的 `CANVAS` 与云端完全相同（`originX/Y` 均为 0），原因未定位。
  → 后查明是导出时「当前激活页」不同造成的渲染差异，非数据问题。
- 标题栏显示的是工程名：我们写 `EPOCH-20`，云端是 `EPOCH-20 rev1（克隆自 buff_x）`，
  这部分像素差是**预期内**的，可用 `--name` 对齐。
  → 对齐后 5/5 页逐像素完全一致。

---

## 2026-12-07 · `.epru` → `.eprj3` 重建工具（不退出登录的自动化路径）

### 起因

云端工程是 `online` 模式，`mode` 只能在 offline / half-offline 之间切，**online 不能切**，
所以「本地 `.eprj3`」这条路原本被当成必须退出登录才能走。

绕开登录的唯一自动化路径是：客户端**可以只读云端记录流**，把 `.epru` 手工还原成 `.eprj3`。
代价是要自己处理 Y 轴翻转——错一个字段不会报错，只会**画错**。

这一条被做成了工具 `tools/epru2eprj3.py`，并且把「画错」变成可判定的断言。

### 做了什么

1. **取证**，不靠记忆：
   - `lceda-pro doc format --search originY` 取到 `TYAxisDirection` 全文（翻转表是
     「文档类型 × 图元类型」双键，只有原理图族参与）；
   - 客户端自带 `docs/easyeda-format.md`、`easyeda-cli.md`；
   - 官方 `easyeda/eprj3-format` 仓库的 README **与真实样例工程** `example/eprj3-example/`
     （含索引文件本体）。
   - 结论沉淀到 `docs/FORMAT-NOTES.md`，每条带复现命令。
2. **写工具** `tools/epru2eprj3.py`：
   - 按 `(docType, uuid)` 归并，修掉重复 `DOCHEAD` 造成的 `COMPANION_MISSING`；
   - 去掉内容完全相同的重复原子行；
   - 按双键表做 Y 翻转并打 `up`；
   - 库文档按**引用闭包内嵌**进 `.esch2` / `.epcb2`（含 `blob:` 记录级引用）；
   - 拼 `.eprj3` 索引（结构对齐官方样例）；
   - `--selftest` 逐行断言、`--validate` 调 `lceda-pro format validate`。
3. **验收**（同一份真实工程 `STM32F407机器人主控板`，6.4 MB / 19,022 行）：

   ```
   文档 201 份 / 记录 19022 条
   文件 6 份；内嵌库文档 {'DEVICE': 158, 'SYMBOL': 169, 'FOOTPRINT': 99, 'BLOB': 5}
   翻转 6141 行，透传 12540 行，合并重复 DOCHEAD 325 条，去重原子 16 条
   自检：PASS
   外部校验：3/6 通过
   ```
   - **自检 PASS** = 逐行比对「输出 == 输入，只有表内字段被取反、只有表内行多了 `up`」。
     漏翻、多翻、误改（比如把 `radius` 也取反）都会在这里失败，而不是等到画错。
   - 3 份未通过的 error **全部是源数据缺口** `SCHEMA_REQUIRED / preferenceConfig × 4`。
   - 客户端 `open --path <EPOCH-20.eprj3> --headless` 后会话标题变为
     `EPOCH-20 | 嘉立创EDA(专业版) - V4.1.126`，即**工程被真实加载**。

### 明确的取舍

- `PREFERENCE.preferenceConfig` **不补**。补一个空默认等于替用户改设计规则，
  会静默改变 DRC 结果——这是"看起来能跑了，其实结论变了"，比缺字段更糟。
- `.ecfg` / `.evar` **不生成**：云端记录流里没有对应文档，编不出来。
- 引用的图片 BLOB 缺失时**不拿 `IMAGE/*.webp` 硬凑**：sha256 对不上就不是同一张图。

### 还没证明的（截至当时；像素级对图已由后续条目补齐）

- **像素级对图没做**。目前"翻对了"的依据是：格式参考的方向定义 + 官方样例 +
  逐字段取反断言 + 客户端能加载并校验。要彻底闭环，需要导出同一图页的 PNG，
  和云端原图做叠图比较。`eda.sch_ManufactureData.getPngFile` 存在但签名未取到，
  这次没继续挖。
- 3/6 文件带 `preferenceConfig` 缺口时，客户端是否在某些操作上仍会拒绝，未测。

