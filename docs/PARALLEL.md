# 双模型并行子任务

一个核查里往往有两种活：**读与判断**（翻约束、翻器件证据、找缺口）和**跑与汇总**（连着调门禁工具）。
它们互不依赖，串行做就是让人等。这个仓库用 `tools/agent_fanout.py` 让两个模型各跑各的循环，
各带自己的工具，各自落盘。

## 怎么分工

角色决定厂商，写死在 `tools/model_router.py` 的角色表里：

| 角色 | 厂商 | 擅长的活 |
| --- | --- | --- |
| `architect` | DeepSeek | 读文件、找矛盾、给方案——代码与结构类判断 |
| `runner` | MiniMax | 长链路工具调用、把多份输出汇总成结论 |

分工不写在代码里，写在 plan 里：

```json
{
  "name": "case-b-audit",
  "max_turns": 5,
  "agents": [
    {"role": "architect", "task": "读约束与器件文件，核对证据是否齐全…",
     "tools": ["read_file", "list_files"]},
    {"role": "runner", "task": "对案例 B 依次调用 run_gate / run_clock_tree / run_fw_size…",
     "tools": ["run_gate", "run_clock_tree", "run_fw_size"]}
  ]
}
```

`python tools/agent_fanout.py --plan plans/case_b_audit.json --run runs`

## 工具

每个 agent 只能用它被允许的工具，路径一律限制在仓库内：

| 工具 | 作用 |
| --- | --- |
| `read_file(path)` | 读仓库内文本文件（≤200KB） |
| `list_files(prefix)` | 列目录文件（≤200 个） |
| `run_gate(constraints, old?, elf?, device?)` | 跑完整门禁，返回总判决与逐环节结果 |
| `run_clock_tree(constraints, device)` | 只跑时钟树与 CAN 位时序 |
| `run_fw_size(elf, device, constraints?)` | 只跑体积测量 |

工具失败会把错误作为工具结果回给模型，不会把 agent 打挂。

## 产物

```
runs/<时间戳>-fanout-<name>/
  fanout.json            两个 agent 的耗时、调用数、状态、目��
  architect/answer.md    DeepSeek 的结论
  architect/transcript.json  逐轮：说了什么、调了什么工具、返回了什么
  architect/llm/000N-*.json  每次模型调用的完整请求与响应
  runner/…               同上，各写各的，互不覆盖
```

## 实测

同一份 `plans/case_b_audit.json`，本机跑两次：

| 方式 | 总耗时 |
| --- | --- |
| 并行（`ThreadPoolExecutor`） | **9,812 ms** |
| 顺序（`--sequential` 对照） | 17,376 ms |

两侧各自耗时约 5–7 s 与 10–12 s，并行后总耗时≈较慢的那个，不再相加。

## 和 DSH 原生委派的区别

DSH 自己有 `subagent`/`subagent_fork`，也支持指定 `provider`/`model`，但受 **Session 级授权**限制：
策略在会话创建时写入，之后不能追加。新会话按 `~/.dsh/profiles/desktop/cordis.patch.yml` 里的
`subagent-model-selection-settings` 授权路由，老会话不追溯。

`agent_fanout.py` 不依赖这条授权：它直接用两家 API，跑在任意进程里，CI 也能跑。
代价是它不共享对话上下文——每个 agent 只拿到 plan 里那段任务描述。要"带着整段对话去并行"，
用 DSH 的 `subagent_fork` 更合适。
