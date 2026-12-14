# clipdump

简体中文

**剪贴板考古镜** —— 你以为剪贴板只是「Cmd+C 一下」，其实它在 macOS 侧的痕迹
埋了**三层**：当前板上挂着多种类型 flavor（明文文本、图像位、Finder 文件引用、
外部 App 私有数据）、系统侧流转着多个命名 pasteboard、统一日志里存着每一次
显式更新（changeCount 账本）、每一次他进程读板（允许/拒绝/静默）、Spotlight
索引器的持续盯梢。

卖机器、交接 Mac、安全盘点前，这几层几乎没人看过——
板上的明文段落谁都能读走、沙盒 App 还在读板试探、伪装系统前缀的进程翻过你的板子。

clipdump 一次只读盘点这三层，给 **16 类判决** + 读板进程画像 + 最长无翻转窗指标，
全程零联网、零写入、**不读剪贴板内容**——只看「有什么类型、多大、谁在读」，
内容本体一个字节都不取。也绝不写入剪贴板：不调 pbcopy/pbpaste，
不碰 NSPasteboard 的任何写 API。

单文件，零依赖（纯 Python 3.8+ 标准库），拷走就能跑。macOS 为主；
Linux 上 osascript / log 相关面自动跳过，报告器照常工作。

## 解决什么问题

* 「复制的密码一直挂在剪贴板上」→ **M01 明文 flavor + L05 长挂无翻转窗**：
  板上明文谁读得走、挂了多久，一眼出数
* 「有没有 App 在偷看我复制的东西」→ **L04 被拒绝读板 + L03 画像缺口 +
  S01 Spotlight 盯梢**：读板画像三路对账
* 「这个进程名怎么是 com.apple. 开头」→ **L07 伪装进程读板**：
  真系统进程住在 LaunchDaemon 里，读板的不一定是真苹果
* 「截图复制的图挂在板上多久了」→ **M02 图像位 + M03 文件引用/promised file**：
  只记类型与字节数，内容永不读取
* 「交接前后剪贴板行为变了没」→ **基线漂移**：`--baseline/--compare` 对账两次扫描

## 16 类判决

| 编号 | 判决 | 级别 |
|---|---|---|
| M01 | 板上挂着明文文本 flavor | T1 |
| M02 | 板上含图像位（内容从不读取） | T1 |
| M03 | 板上挂着文件引用 / promised file | T1 |
| M04 | 外部 App 私有 flavor 在板 | T1 |
| F01 | 类型横跨 ≥2 个不相干象限 | T1 |
| P01 | 「通用」板之外还有系统命名 pasteboard | T2 |
| P02 | 系统命名 pasteboard 数量异常（≥4） | T2 |
| L01 | 统一日志存有显式更新账（changeCount 可循） | T1 |
| L05 | 最长无翻转窗 ≥1h：内容挂得越久窗口越大 | T1 |
| L02 | flattened-data 摊平写入者现身 | T2 |
| L03 | 读板进程在日志里查不到权限判定 | T2 |
| L04 | 日志坐实被拒绝读板（沙盒 App 在试探） | T2 |
| S01 | Spotlight pasteboardIndexing 在扫描板上条目 | T3 |
| S02 | 剪贴板通知/XPC 噪声现身 | T3 |
| L06 | 读板进程 CFPasteboardRef 建立失败 | T3 |
| L07 | 伪装 com.apple. 前缀的进程在读板 | T3 |

基线漂移走独立的 diff 模式（`--baseline/--compare`），按判决编号输出计数漂移，
不占判决编号。

## 快速开始

```bash
# 方式一：直接拉单文件（仅标准库，Python 3.8+）

# 方式二：git clone 整仓（含 README / 演示夹具）

# 全量扫描（只读，约 1 分钟——大头是统一日志查询）
python3 clipdump.py

# 沙箱演示（内置夹具，不碰真机——教学/截图/CI 友好）
python3 clipdump.py --demo

# 机器可读 / 只看摘要
python3 clipdump.py --json
python3 clipdump.py --summary

# 日志回看窗改 12h（默认 24h）；跳过实时元数据探测
python3 clipdump.py --log-hours 12
python3 clipdump.py --no-jxa

# 64 项自测（fixture 驱动，零真机依赖，CI 友好；结束时自清理产物）
python3 clipdump.py --selftest

# 基线导出（脱敏：进程名掩码、URL/路径折叠、无内容本体）与漂移对比
python3 clipdump.py --dump-dir clipdump_out
python3 clipdump.py --baseline clipdump_out/baseline.json --compare clipdump_out/baseline.json
```

## 只读保证

* 读板只用 `clipboard info`（类型名 + 字节数）与 JXA 元数据
  （changeCount / 条目数 / 类型名清单）——**任何内容数据 API 都不调用**
* 不写板：源码内自测断言无 `NSPasteboard` 写 API / pbcopy / pbpaste 调用
* `--dump-dir` 导出物里进程名、URL、路径全部脱敏，且不含任何内容本体
* 判决只是情报，不是清理指令：明文挂板、读板允许都是 macOS 正常行为，
  危不危由你判断——clipdump 只把这些痕迹从「没人看过」变成「一眼出数」

## 已知边界

* 统一日志默认只回看 24h（系统日志保留期与扫描时长取舍）
* `log show` 需要 shell 有日志读取权限；权限受限时日志层自动为空，其余层照常
* osascript 需要自动化授权；被拒时实时层标记不可用，其余层照常
* `clipboard info` 的可见类型是 AppleScript 视角的第一类型；完整类型清单以
  JXA `types` 为准（两路交叉，缺一路时另一路兜底）
* 日志行被系统标 `<private>` 时部分进程名不可得，归入画像缺口而非硬伤

## License

MIT
