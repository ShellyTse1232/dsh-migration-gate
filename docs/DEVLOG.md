# 开发日志

> 按日期倒序。只写**做成了什么、拿什么证明、还差什么**。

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

### 仍未解决

- POWER / MCU 两页有 mean|Δ灰|≈12 的网格灰度差（结构差仅 0.1%–0.2%）。
  两页的 `CANVAS` 与云端完全相同（`originX/Y` 均为 0），原因未定位。
- 标题栏显示的是工程名：我们写 `EPOCH-20`，云端是 `EPOCH-20 rev1（克隆自 buff_x）`，
  这部分像素差是**预期内**的，可用 `--name` 对齐。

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

