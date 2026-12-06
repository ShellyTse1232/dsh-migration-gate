# 案例 C 的固件来源

这个案例要证明的是：固件体积门禁能拦住真实的产品固件，而不是一个凑数的样本。

| 项 | 值 |
| --- | --- |
| 上游 | Black Magic Probe（黑魔法调试器）官方发布 |
| 仓库 | https://github.com/blackmagic-debug/blackmagic |
| 版本 | `v2.0.0` |
| 资产 | `blackmagic-native-st-clones-v2_0_0.elf` |
| 下载 | https://github.com/blackmagic-debug/blackmagic/releases/download/v2.0.0/blackmagic-native-st-clones-v2_0_0.elf |
| 许可证 | GPL-3.0（全文见本目录 `COPYING-GPL-3.0.txt`） |
| 大小 | 974,276 字节 |
| SHA-256 | `c53dad46028cf62f414d8c6ed71da413c658e995c338d1012647cda6418edef3` |

## 为什么选它

1. **是真实产品固件**，不是为测试编的样本。
2. **目标芯片正好是我们导入的这块板子**：STM32F103C8（Blue Pill）。同一个仓库里
   `native-st-clones` 这个变体就是烧到这类板卡上的。
3. **它真的塞不进 64KB**：实测 Flash 94,140 字节，超出 28,604 字节。这个超限是客观事实，
   不是把预算调小做出来的。

## 复现

```powershell
python tools/fw_size.py --elf cases/case_c_size/fw.elf --device devices/stm32f103c8t6.json
python tools/run_cases.py
```

## 许可说明

本仓库代码是 MIT；本目录下的 `fw.elf` 是上游以 GPL-3.0 发布的第三方产物，
仅作为体积门禁的测试夹具随仓库分发。源代码可从上面表格里的仓库获取（tag `v2.0.0`）。
若你要移除这个二进制，删掉 `fw.elf` 即可，其余案例不受影响。
