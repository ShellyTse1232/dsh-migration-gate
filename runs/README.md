# 运行记录

每次带模型的运行都会在这里生成一个目录：`<UTC 时间戳>-<标签>/`。

## 目录结构

| 文件 | 内容 |
| --- | --- |
| `run.json` | 运行元信息：命令、时间、Python 版本、输入文件路径 |
| `llm/000N-<provider>.json` | 第 N 次模型调用：请求全文、响应全文、用量、耗时、HTTP 状态、prompt 的 SHA-256 |
| `events.jsonl` | 事件流水：llm 调用、工具调用、判决 |
| `gate.json` | 确定性门禁的完整输出 |
| `plan.json` | DeepSeek/architect 产出的迁移方案（原文 + 解析结果） |
| `runner.json` | MiniMax/runner 的逐轮记录与工具调用清单 |
| `REPORT.md` | 四段式报告：判决 → 方案 → 执行记录 → 复现 |

## 复现

确定性部分（不需要任何密钥）：

```powershell
python tools/migrate.py --constraints <约束> --old <旧硬件> [--elf <ELF>] --no-llm
```

带模型部分：

```powershell
python tools/migrate.py --constraints <约束> --old <旧硬件> [--elf <ELF>] --run runs --label <标签>
```

模型输出的文字会有差异（同一个 prompt 不保证逐字复现），但**判决不会**：判决只来自
确定性工具，与模型说了什么无关。这也是为什么记录里既有 prompt 哈希，也把 gate.json 单独存一份。

## 关于密钥

记录里只有请求体与响应体，没有请求头。`tests/test_model_router.py` 里有一条用例专门断言
运行记录中不出现密钥字符串。
