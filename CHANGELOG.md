# Changelog

## v1.0.0 (2026-12-14)

首个公开版本。

- 三层只读盘点：当前板 flavor（类型+字节数）/ 实时元数据（JXA changeCount）/ 统一日志 24h 账本
- 16 类判决（M01-M04 / F01 / P01-P02 / L01-L07 / S01-S02），分级 T1/T2/T3
- 读板进程画像三路对账：日志读取记录 × 权限判定 × 伪装前缀检查
- 最长无翻转窗指标（内容挂板时长）
- `--demo` 沙箱夹具演示（零真机依赖）；`--json` / `--summary` / `--log-hours` / `--no-jxa`
- `--dump-dir` 脱敏基线导出 + `--baseline/--compare` 漂移对账
- 内置自测 64 项（fixture 驱动，含守卫断言：无写板 API / 无图像 API / 无家目录泄漏）
- 隐私姿态：全程不读剪贴板内容，不调 pbcopy/pbpaste，不碰 NSPasteboard 写 API
- 真机首扫实证：24h 剪贴板相关日志 11,603 行，读板进程翻车 ×11，Spotlight pasteboardIndexing 持续盯梢
