# 嘉立创EDA 格式笔记（实测，非转述）

> 本文件只记录**实测过**的事实，每条带复现命令。
> 客户端版本：`JLCEDA Pro 4.1.126.e878aa07`（`D:\lceda-pro\lceda-pro.exe`）
> 最后核实：2026-12-07

## 一、事实来源（按可信度排）

| 来源 | 位置 | 用途 |
| --- | --- | --- |
| 客户端内置 CLI 的格式命名空间 | `lceda-pro doc format --search <词>` | 字段级定义，与所装版本严格一致 |
| 客户端自带文档 | `D:\lceda-pro\docs\{easyeda-format,easyeda-cli,cli-for-ai}.md` | 工程格式与 CLI 概念 |
| 官方 eprj3 规范仓库 | `github.com/easyeda/easyeda-eprj3-format` | 目录布局；`example/eprj3-example/` 是真实样例工程 |
| 官方格式 Skill 仓库 | `github.com/easyeda/easyeda-format-skill` | 完整字段规范（本文件未逐条采用） |
| 校验器 | `lceda-pro format validate --file <path>` | 唯一能给出「写盘缺陷」的判据 |

> 版本之间命令与字段会变。**帮助输出与本文冲突时以帮助输出为准**。

## 二、记录流（`.epru` / `.esch2` / `.epcb2`）

每行一条记录，`{外壳}||{载荷}|` + **LF**（不是 CRLF）：

```
{"type":"ATTR","ticket":2,"id":"e1"}||{"key":"...","value":"..."}|
```

- 外壳键序 `type → ticket → id`；还可能带 `client` / `firstTicket` / `pend` / `num`，透传即可。
- 载荷为空串 `""` 表示删除。
- **一个文件可以含多个 `DOCHEAD`**（即多份文档），`format validate` 也按此解析。

### `.epru` 的特殊之处（实测）

- 它是**追加式日志**：同一份文档的 `DOCHEAD` 会重复出现（ticket 不同）。
  按 `DOCHEAD` 顺序切段会切出「只有 DOCHEAD、没有 META」的空段，
  `format validate` 会报 `COMPANION_MISSING`。
- 正确做法：按 **(docType, uuid)** 归并，`DOCHEAD` 只留第一条。
- 同一 `(type, id)` 的原子行也可能被**完全重复**追加（实测 BLOB 行重复 4 次，
  校验器报 `ATOM_ID_DUPLICATE`）。内容完全相同的副本可无损去掉；内容不同则不能替数据裁决。

## 三、Y 轴方向（最容易静默画错的一处）

`doc format --search originY` 给出的 `TYAxisDirection` 原文要点：

| 取值 | 坐标系 | y 增大方向 | 谁在用 |
| --- | --- | --- | --- |
| `down`（默认，**缺字段等价于它**） | 屏幕坐标（图形学） | 向下 | 编辑器内部、云端 |
| `up` | 笛卡尔坐标（数学） | 向上 | **只有** eprj3 本地文件夹工程 |

- 写本地文件 = **y 取反** + 该行打 `"up":"up"`；读回 = 再取反 + 剥掉该字段。翻两次回到原样。
- **只有原理图族参与**：`SCH` / `SCH_PAGE` / `SIM_SCH` / `SIMULATION` / `SYMBOL`。
  `FOOTPRINT` / `DEVICE` / `BLOB` / `PCB` **整段原样透传**（PCB 的 y 语义从未取反）。

### 翻转字段表（判别是「文档类型 × 图元类型」双键，不是只看图元名）

| 图元 | 翻转字段 |
| --- | --- |
| `ATTR` / `TEXT` / `PIN` / `COMPONENT` | `y` |
| `CANVAS` | `originY` |
| `LINE` | `startY`、`endY` |
| `ARC` | `startY`、`referY`、`endY` |
| `OBJ` / `TABLE` | `startY` |
| `CIRCLE` / `ELLIPSE` | `centerY`，以及内嵌 `text.y` |
| `RECT` / `MASK_REGION` | `dotY1`、`dotY2`（`RECT` 另有内嵌 `text.y`） |
| `POLY` | `points` 数组里每个元素的 `y` |
| `BEZIER` | `controls` 的**奇数下标**（每个点的 y 分量） |
| `BUSENTRY` | `pointY` |
| `BUS` | `busEntry` 里每个接入点的 `pointY` |

**一律不翻**：`META` / `GROUP` / `WIRE` / `PART` / `NG_SETTING` / `ELE_PLACEHOLDER`
（这类行连 JSON 都不解析，也不会带 `up`）；以及 `rotation` / `isMirror` / `zIndex`
和所有幅值字段（`height` / `radius` / `radiusX` / `radiusY` / `length` /
`expandHeight` / `rowSizes` / `colSizes` / `lineHeight`）。

> `WIRE` 不翻，但它的成员 `LINE` 是翻的。`POLY` 在原理图域是 `points`（点数组）、
> 在封装域是 `path`（路径串）——同名不同义，按图元名分派会把封装的多边形也翻掉且不报错。

## 四、eprj3 目录与索引

```
MyProject/
├── MyProject.eprj3          # 工程索引（JSON），创建工程时唯一生成的文件
├── sch/
│   └── <原理图名>/
│       ├── <图页名>.esch2
│       ├── <原理图名>.ecfg  # 设计规则/配置
│       └── <原理图名>.evar  # 装配变量
├── pcb/
│   └── <PCB 名>.epcb2
└── panel/
    └── <面板名>.epan2
```

- 名称取自**文件名**；工程名取自文件夹名与 `.eprj3` 文件名。
- 索引真实结构（取自官方示例 `eprj3-example.eprj3`）：顶层 `snake_case`
  （`name` / `owner_uuid` / `creator_uuid` / `created_at` / `updated_at` /
  `modifier_uuid` / `content` / `archive` / `cbb_project` / `thumb` / `ticket` /
  `g_ticket` / `boards` / `block_symbol_attrs_groups` / `default_sheet` /
  `branch_uuid` / `pcb_count` / `format:"folder"` / `config`），
  文档树在 `profile` 下且用 `camelCase`：
  `profile.{boards,schematics,sheets,pcbs,panels,blockSymbols,owner,simSchematics,simulations}`。

### 库文档是**内嵌**的，没有独立库文件（实测）

`format validate` 对单文档输出的 `REF_UNVERIFIABLE` 提示原文：

> 整工程 / 整文件导出会**内嵌被引用的库文档**；只导出单张图页或单块 PCB 时不会带，属正常。

所以 `SYMBOL` / `FOOTPRINT` / `DEVICE` / `BLOB` / `FONT` 应当写进**引用它们的那个文件**，
一个 `.esch2` / `.epcb2` 因此含多个 `DOCHEAD`。规范也写明：
未被任何已放置元件引用的游离库数据，**导入时被忽略**。

引用有两种粒度，都要认：

1. **文档级**：`ATTR` 的 `Symbol` / `Device` / `Footprint` 存目标文档 uuid；
2. **记录级**：`OBJ.content` 的 `blob:<sha256>` 指向 `BLOB` 文档里**某条记录**的 id，
   而 `BLOB` / `FONT` 是**常量文档**（uuid 就是 `"BLOB"` / `"FONT"`），
   只按文档 uuid 查永远查不到。

## 五、已知缺口（源数据里就没有，本工具不编）| 项 | 表现 | 处理 |
| --- | --- | --- |
| `META.source` | 部分 META 缺该必填键 | 补空串（官方示例该字段恒为 `""`），逐条登记 |
| `PREFERENCE.preferenceConfig` | PCB / 封装里的 `PREFERENCE` 行缺必填键 | **不补**。空默认等于替用户改设计规则，静默改变 DRC 结果 |
| `.evar` | 装配变量；官方模板 `templates/schematic.evar` 是 **0 字节** | 写空文件（合法且不含任何语义） |
| `.ecfg` | 官方模板 `templates/schematic.ecfg` 里是**真实 RULE 行**（`copperThickness1oz/2oz`、线宽 0.127/0.203/2.54 mm） | **不生成**：套模板等于替用户定设计规则，会改变 DRC |
| `OBJ` 引用的图片 BLOB | 引用的 sha256 在记录流里找不到 | 报 `REF_DANGLING`，不拿 `IMAGE/*.webp` 硬凑（哈希对不上） |

## 三·补、实测：读取侧到底翻不翻（2026-12-07，推翻文档假设）

格式参考说"读回时再取反一次"。**实测这个客户端不这么做。**

方法：同一份 `.epru`，用 `--flip-mode {off,negate,up}` 生成三个工程，各自
`open --headless` → `eda.sch_ManufactureData.getPngFile()` 导出 5 张图页，
与云端原工程的导出逐像素比较。

| 模式 | POWER | MCU | SIGNAL | IO | Protection |
| --- | --- | --- | --- | --- | --- |
| `up`（取反+打 up） | 40.5% | 54.5% | 45.2% | 43.6% | 41.8% |
| `negate`（只取反） | 40.5% | 54.5% | 45.2% | 43.6% | 41.8% |
| `off`（不翻） | **0.18%** | **0.13%** | **0.12%** | **0.000%** | **0.000%** |

（表内是结构差异像素占比；`off` 的 0 表示**逐像素完全一致**。）

三条结论：

1. **`up` 与 `negate` 结果完全相同** → 读取端**完全忽略 `up` 字段**，不做读取侧翻转。
2. 写成本地坐标系（取反）会让整页**上下镜像**——这正是镜像图观察到的现象。
3. **不翻转**（直接写云端 Y 向下坐标）才与云端原图一致。

因此本工具默认 `--flip-mode off`。

### 一个容易搞错的模式事实（2026-12-08 实测）

`open --path <X.eprj3>` 会把**整个客户端**从 `ONLINE` 切成 `HALF_OFFLINE`，关掉会话也不回退：

| 时刻 | mode |
| --- | --- |
| 打开本地工程前 | `ONLINE` |
| 打开本地工程后 | `HALF_OFFLINE` |
| 关闭该会话后 | `HALF_OFFLINE`（不回退） |

CLI 也写明：`online` **不能**作为 `mode switch` 的目标，只有重新登录才会回到 online。

**受影响的范围要说清**（实测）：

| 对象 | 切到 half-offline 之后 |
| --- | --- |
| 已经登录的窗口 | **保持自己的登录态**（`eda.sys_Environment.getUserInfo()` 仍返回真实账号） |
| 之后新建的会话 | 匿名占位身份（`username: "LCSC"`，uuid 为占位值） |

⚠️ 两个指标会打架，别只看一个：

- CLI `mode query` → `HALF_OFFLINE`
- 客户端自身的 `eda.sys_Environment.isOnlineMode()` → **`true`**

也就是说"CLI 的运行模式"和"客户端是否在线"不是同一个开关，二者的对应关系尚未查清。
不要拿 CLI 的 `mode` 当"客户端已离线"的证据。

所以"看起来像被登出"只发生在**新建会话**上，不会把已登录的窗口踢下线。

因此上面那组像素实验**是在 half-offline 下做的**——而这正是 eprj3 本地工程的正式使用模式。
结论不变，且边界更清楚：`--flip-mode off` 在该模式下 5/5 页逐像素一致；
不存在"online 模式打开本地工程"这种情况。

### 那条「网格灰度差」是假象（2026-12-08 查清）

早期把 POWER / MCU 两页的 `mean|Δ灰|≈12` 记成未解决问题。实际根因是**复现方法**：

> 导出 PNG 时，**当前激活的那张图页**网格画得更淡（灰阶 245），其余页是 211。
> 云端会话当时激活的是 MCU，而重建件默认打开第一页（POWER），于是两次各有一页淡、一页浓。

验证（两边都激活 MCU 后再导出）：

| 页 | 差异像素 |
| --- | --- |
| IO / MCU / Protection | **0** |
| POWER / SIGNAL | 约 1990，全部落在标题栏那一行工程名 |

再把工程名对齐（`--name "EPOCH-20 rev1（克隆自 buff_x）"`）重新导出：

**5/5 页逐像素完全一致（差异像素 0）。**

结论：不是数据差异，也不是渲染 bug。**做旧/新渲染对照时必须固定两件事——当前激活页、工程名**，
否则会把这两个变量误读成"数据不一致"。
`off` 模式下 POWER / MCU 两页仍有 mean|Δ灰|≈12 的**网格灰度**差（结构差仅
0.1%–0.2%，集中在标题栏工程名文字）；IO 与 Protection 完全一致。

## 七、现成实现与许可证（2026-12-07 查证）

写盘方向的权威实现是存在的，**不必从零造**：

| 项目 | 许可证 | 能做什么 | 不能做什么 |
| --- | --- | --- | --- |
| [`easyeda/easyeda-eprj3-skill`](https://github.com/easyeda/easyeda-eprj3-skill) | **MIT** | eprj3 **作者库**：`scripts/lib/eprj3.js`（80 KB，即包 `main`）、`templates/{project-index.eprj3,schematic.ecfg,schematic.evar,sheet.esch2,pcb.epcb2}`、校验/ERC/DRC | 输入是 `design.json`（**生成新工程**），不解析云端 `.epru` 记录流 |
| [`lceda-connect`](https://www.npmjs.com/package/lceda-connect) | **GPL-3.0-only** | `epro2 analyze`、`eprj3 validate`、网表导出、MCP/CLI | **GPL 有传染性**；GitHub 仓库已 404（只能从 npm 包读） |
| [`easyeda/easyeda-viewer`](https://github.com/easyeda/easyeda-viewer) | Apache-2.0 | 浏览器内解析并渲染 eprj3 / epro2，做像素级对照的基准 | 只读，不写盘 |

**结论**：`.epru`（云端记录流）→ `.eprj3` 的**转换器没有现成的**——官方默认路径是半离线模式直接建工程。
但"写 eprj3"这一半有 MIT 实现可对齐；"读 eprj3"有 Apache-2.0 实现可对齐。
本工具的翻转表来源是**所装客户端自己的 `doc format`**（版本匹配），与上述实现应一致。

## 八、复现命令

```powershell
# 格式参考（字段级）
& 'D:\lceda-pro\lceda-pro.exe' doc format --search originY | Out-String

# 校验一个记录流文件（.epru / .esch2 / .epcb2 均可）
& 'D:\lceda-pro\lceda-pro.exe' format validate --file <path> | Out-String

# 打开一个 eprj3 工程并拿到会话（用完记得 --destroy，否则漏窗口）
& 'D:\lceda-pro\lceda-pro.exe' open --path <X.eprj3> --headless | Out-String
& 'D:\lceda-pro\lceda-pro.exe' session close --session <id> --destroy | Out-String
```

> PowerShell 直接 `$x = & lceda-pro ...` 拿不到 stdout（CLI 自己会提示），必须 `| Out-String`
> 或 `Start-Process -RedirectStandardOutput`。

## 九、网表等价验收（判断"还原得对不对"的正确判据）

截图只能证明**画得一样**，网表才能证明**连得一样**。约束迁移门禁读的是引脚-网络映射，
所以验收应该落在网表上。

```powershell
# 1) 从一个已打开的会话导出原生网表（服务端 base64 回传，避开终端编码）
python tools/netlist_check.py export --session <sid> --out runs/eprj3/EPOCH-20/netlist-cloud.enet

# 2) 对账
python tools/netlist_check.py compare A.enet B.enet --json report.json     # 默认口径
python tools/netlist_check.py compare A.enet B.enet --strict              # 零差异
```

实测（云端原件 vs 重建件）：

```
元件 177 / 引脚 713 / 网络 168   —— 两侧完全相同
差异：结构 0 / 文本 0（编码伪影 0）
结论：PASS（--strict 亦 PASS）
```

**判定口径**（`tools/netlist_check.py` 内固化的，不是人眼看）：

| 类别 | 内容 | 默认判定 |
| --- | --- | --- |
| 结构性 | 元件/引脚集合、引脚→网络、器件身份字段 | 出现即 FAIL |
| 文本 | 其余 props 取值（描述、厂商…） | 出现即 FAIL |
| 编码伪影 | 一侧含 U+FFFD、另一侧正常且通配匹配 | 不计 FAIL；`--strict` 下 FAIL |

`projectId` 必然不同（由工程位置派生），比对前剔除。

> ⚠️ `getNetlistFile` 的类型参数是 `'JLCEDA'`，**不是** `'JLCEDA_PRO'`；
> 传错不报错，只返回 `undefined`。

## 十、把真实工程接到门禁（端到端命令）

```powershell
# 1) .epru -> .eprj3
python tools/epru2eprj3.py --epru <X.epru> --out runs/eprj3/EPOCH-20 --name EPOCH-20 --selftest --validate

# 2) 打开工程拿会话（--headless；用完必须 --destroy）
& 'D:\lceda-pro\lceda-pro.exe' open --path runs/eprj3/EPOCH-20/EPOCH-20.eprj3 --headless | Out-String

# 3) 导出网表
python tools/netlist_check.py export --session <sid> --out runs/eprj3/EPOCH-20/netlist-local.enet

# 4) 与云端原件对账
python tools/netlist_check.py compare netlist-cloud.enet netlist-local.enet --strict

# 5) 网表 -> 门禁硬件事实
python tools/enet_facts.py netlist-local.enet --out runs/eprj3/EPOCH-20/old_device.json

# 6) 门禁判决
python tools/gate.py --constraints <case>/constraints.json --old old_device.json --device devices/stm32f407vgt6.json
```

实测输出：

| 输入 | 判决 | 退出码 |
| --- | --- | --- |
| 目标 `STM32F407VGT6` | FAIL 型号错配（`STM32F407VET6TR ≠ STM32F407VGT6`） | 1 |
| 目标 `STM32F407VET6TR`、未核实 | PENDING 型号 / PASS 时钟（168-42-84 MHz） | 2 |

> ⚠️ 第 6 步里 `--device` 用的 `stm32f407vgt6.json` 是 **1 MB Flash** 的器件，
> 而本工程是 **512 KB** 的 VET6。没有 ELF 时体积环节是 PENDING、容量没被用到；
> 一旦开始量体积，必须先补 `devices/stm32f407vet6.json`，否则余量算错。


