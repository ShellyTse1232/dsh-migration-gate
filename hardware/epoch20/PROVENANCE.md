# EPOCH-20 固件与引脚配置（来源与许可）

本目录收录上游 EPOCH-20 主控固件的两份派生件，用于门禁的「固件适配性」与「固件体积」判据。

## 1. `firmware/1.ioc`

| 项 | 值 |
| --- | --- |
| 上游 | https://oshwhub.com/buff_x/the-second-generation-of-epoch20 （立创开源广场，允许复刻） |
| 来源 | 上游附件 `EPOCH-MAIN.7z` 内的 `1/1.ioc` |
| 改动 | 无（逐字节未改） |
| SHA-256 | `2A263872E64C5C1D05FBBFA90BAD21EE255EB7AACAE5404146FD6C99EB90C743` |

## 2. `firmware/epoch_main.elf`

| 项 | 值 |
| --- | --- |
| 来源 | 同一份上游工程的 CubeMX + MDK 工程（35 个 C + 1 个 startup） |
| 构建 | `build-src/build_epoch.py`，xPack ARM GCC 15.2.1；清单/宏/包含路径取自上游 `MDK-ARM/1.uvprojx` |
| 替换项 | startup 用 CMSIS 模板的 `gcc/startup_stm32f407xx.s`；链接脚本用 `build-src/link_f407ve.ld`（512 KB Flash / 128 KB RAM） |
| 大小 | 53,976 字节（ELF，含调试信息） |
| SHA-256 | `8e9d0742769b8694402d0cb6ab9f3cd7263b121bbd6d64041bd3b59a981c52a5` |
| 门禁实测 | Flash 20,508 B / 512 KB；RAM 9,984 B（含链接脚本预留的 1,536 B 栈堆） |
| 许可证 | GPL-3.0（全文见本目录 `COPYING-GPL-3.0.txt`） |

**边界**：这是 GCC 移植，不是作者 MDK-ARM 二进制的复现，体积与指令不可能逐字节一致；没有上板，
结论止于「能编译、能链接、门禁能量体积」。

### 复现

```powershell
# 先把上游 EPOCH-MAIN.7z 解到 build_epoch.py 里的 SRC 路径（本机实测：D:\EDA\research\candidates\epoch20\fw\EPOCH-MAIN\1）
python hardware/epoch20/firmware/build-src/build_epoch.py
```

脚本对作者源码树只读；输出在 `hardware/epoch20/firmware/build-src/build/`（该目录被 `.gitignore` 的 `build/` 规则排除）。

## 许可说明

仓库代码是 MIT；本目录下的 `1.ioc` 与 `epoch_main.elf` 来自 GPL-3.0 的上游项目，
仅作为门禁的测试夹具随仓库分发。上游地址见上表；若移除这两个文件，案例 G 会退回 PENDING。
