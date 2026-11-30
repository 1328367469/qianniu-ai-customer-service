# 千牛 AI 客服工作台系列（两条技术路线）

> 本 README 由项目内已有文档与源码结构整理生成。标注「待补充」的字段表示无法从现有项目内容确认，未作推测。

## 一、项目名称
千牛 AI 客服工作台系列（两条技术路线）

## 二、用途
面向淘宝店铺千牛接待中心的桌面端 AI 客服，保留两条技术路线：视觉方案（截图识别）与 v2 DOM/UIA 方案。

## 三、主要功能
- 千牛AI客服工作台（视觉方案）：屏幕截图 + Qwen-VL 视觉识别 + LLM 生成回复 + 键鼠模拟，实现监控→读聊天→生成→粘贴→发送闭环；FAQ 精确库 + 文档 LLM 兜底；GUI 四页签（控制台/知识库/配置/统计）；审计落库；PyInstaller 单文件 exe
- 千牛AI客服工作台_v2_DOM（UIA 方案）：以千牛桌面端“讲述人模式”暴露的 UI Automation 控件为主链路，原生 UIA 定位客户标题、输入框与发送按钮，避免全屏 OCR 与坐标漂移；OCR 仅作图片消息/无文本时的受限兜底
- 单实例运行、二次启动唤回窗口

## 四、实现效果
在非技术用户的 Windows 机上以单文件 exe 运行，自动处理千牛待回复客户；v2 方案提供更稳定的控件级链路。

## 五、目录结构
```
千牛AI客服工作台系列/
  千牛AI客服工作台/
    _trash/
    app/
    build_145708/
    build_151144/
    build_151334/
    build_152143/
    build_153555/
    build_153724/
    build_160147/
    build_162258/
    build_162632/
    build_162845/
    build_162930/
    build_170306/
    build_runtime_163022/
    tools/
    发布包/
    _probe_secondscreen.png
    build.py
    dist_latest.txt
    启动夜间监控.cmd
    项目交接摘要_CodeX.md
  千牛AI客服工作台_v2_DOM/
    .pytest_cache/
    app/
    build_dashboard_20260926_180917/
    build_dashboard_20260926_181008/
    build_dashboard_20260926_182802/
    build_dashboard_20260926_183304/
    build_dashboard_20260926_183417/
    build_dashboard_20260926_183538/
    build_dashboard_20260926_185652/
    build_dashboard_20260926_190016/
    build_dashboard_20260926_192814/
    build_dashboard_20260926_193206/
    build_dashboard_20260926_223513/
    build_dashboard_20260926_223938/
    build_dashboard_20260926_224850/
    build_dashboard_20260926_224941/
    ... 等 32 个文件
```
> 说明：本仓库仅保留源码、文档与轻量交付物，已按去重决策与上传范围排除可执行文件、数据库、缓存、构建工具链与大体积二进制。

## 六、运行 / 使用方式
视觉方案见 `千牛AI客服工作台/项目交接摘要_CodeX.md` 与 `发布包/使用说明.md`（exe + data 必须同目录）；v2 方案见 `千牛AI客服工作台_v2_DOM/README.md`（先运行 `python tools/uia_fast_probe.py` 验证控件，再由 `src/service.py` 提供服务）。

## 七、注意事项
- 按去重决策，两条技术路线均保留（非简单新旧版本关系）。
- 真实客户聊天中只允许发送真实业务回复，禁止测试/演示文本。
- 依赖 DashScope（Qwen-VL / qwen-plus）等外部 API，需自备密钥；密钥不得提交公开仓库。
- 视觉方案依赖 pillow、pywin32、requests 与 tkinter；打包用带 tkinter 的 system Python。
- 本目录按上传范围排除了 exe/大体积发布包，仅保留源码与文档。
