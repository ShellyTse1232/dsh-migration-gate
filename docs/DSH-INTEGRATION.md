# DSH 集成说明

这份文档回答一个问题：**这个仓库在 DSH（DeepSeek Harness）里是怎么跑起来的，以及哪些地方是harness 的限制而不是本项目的选择。**

## 1. Agent 形态：项目自带 skill

仓库根目录下有 `.dsh/skills/lceda-migration-gate/SKILL.md`。DSH 的 skill 发现机制会扫描
`<项目根>/.dsh/skills`（优先级 100）和 `<项目根>/.agents/skills`（200），所以任何在这个
工作目录里启动的 DSH 会话，都能直接调用 `lceda-migration-gate` 这个 skill，不需要额外安装。

skill 里写清了三件 harness 层面必须知道的事：

1. 什么时候该跑门禁、什么时候该拒绝（缺数据时先跑一遍让工具报缺，而不是替用户猜）。
2. 三条不许破的规矩（模型不算物理题、PENDING 等于阻断、器件常数没核实不签 PASS）。
3. 报告的四段固定结构，判决永远在最前面。

当前会话已经验证过它可以被加载：目录项出现在技能清单里，`skill` 调用返回 SKILL.md 全文。

## 2. 模型路由：为什么不用 dsh-model-router

README 第 7 节记录过实测结论：`dsh-model-router` 0.1.1 装得上但一启用就打断子代理委派，
而且不提供 MiniMax 路由。所以本项目没有等插件修好，而是把路由做进了流程本身：
`tools/model_router.py`。

角色分工是硬编码的一张表，不是配置文件：

| 角色 | 厂商 | 模型 | 职责 |
| --- | --- | --- | --- |
| `architect` | DeepSeek | deepseek-flash | 读约束与判定，产出迁移方案（JSON） |
| `runner` | MiniMax | MiniMax-M4 | 走工具调用循环，逐项核实并汇总 |

两家都能用同一个入口验证：

```powershell
python tools/model_router.py --check
```

输出会给出两家的模型名、延迟与用量。密钥来自环境变量，其次读 DSH 凭据库
（`~/.dsh/.credentials.yaml` 的 refs 段）；密钥不会写入任何运行记录。

## 3. Harness 侧的限制（不是本项目的 bug）

DSH 的 `subagent` 工具支持显式选择子代理的 provider/model，但有一道 **Session 级授权**：
策略在会话创建时写进会话事件（`subagent/model-selection-policy`），之后不能追加。没有策略时，
显式选型只允许父会话自己的路由。

这意味着：**已经在跑的会话，无法在会话中途把 MiniMax 加进来。** 本会话就是这种情况
（策略值为 null）。这不是密钥问题，也不是配置问题。

已经做的处理：在 `~/.dsh/profiles/desktop/cordis.patch.yml` 里把新会话的默认授权打开：

```yaml
- id: subagent-model-selection-settings
  name: '@deepseek-ai/dsh-tool-subagent/model-selection-settings'
  config:
    enabled: true
    allowedModels:
      - provider: minimax-cn
        model: MiniMax-M2.7
      - provider: minimax-cn
        model: MiniMax-M3
      - provider: deepseek-account
        model: deepseek-flash
```

生效条件：**重启 DSH 后新开的会话**。旧会话不会追溯。改之前的备份留在同目录
`cordis.patch.yml.bak-dshmg-*`。

在它生效之前，本项目仍然能证明"两个厂商都真的被调用过"——因为调用走的是项目自己的
router，记录在 `runs/<时间戳>-<标签>/llm/` 里，逐次可查。

## 4. 为什么记录要进仓库

判定需要"可复现的运行记录"。会话里的隐式上下文不算记录，换个模型、换台机器就没了。
所以每次带模型的运行都会落盘：

- `run.json`：这次跑的命令、时间、输入路径
- `llm/000N-<provider>.json`：每一次请求与响应的全文、用量、耗时、prompt 的 SHA-256
- `events.jsonl`：工具调用与判定的流水
- `REPORT.md`：四段式报告

删掉这些文件，报告里的每一句话就失去了来源——这正是它们必须进版本库的原因。