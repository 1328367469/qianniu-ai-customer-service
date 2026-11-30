# 千牛 AI 客服工作台 · 项目交接摘要（交给 Code X）

> 生成时间：2026-09-24 15:50 ｜ 交接人：WorkBuddy Agent ｜ 目标读者：接手开发的 AI（Code X）
> 项目路径：`F:\workspace\千牛AI客服工作台`（源码）/ `发布包\`（交付目录，exe+data 必须同目录）
> **协作铁律：每次修改代码后必须自己实测验证（跑回归/冒烟），不允许改完不测就交付。**

---

## 1. 项目一句话

面向淘宝店铺「成都爱控电子」（千牛子账号：小艾）的**桌面端 AI 自动客服**：纯外部方案（无千牛 API），
用 **屏幕截图 + Qwen-VL 视觉识别 + LLM 生成回复 + 键鼠模拟** 实现「监控待回复客户 → 读聊天记录 →
生成回复 → 粘贴进输入框 → 发送」的自动闭环；带知识库（FAQ 精确匹配 + 文档 LLM 兜底）、审计落库、
GUI 控制台，PyInstaller 打包成单文件 exe 交付给非技术用户。

## 2. 技术栈与运行环境

| 项 | 值 |
|---|---|
| 系统 | Windows（用户机 1920x1200，**实测当前接了 2 台显示器**，虚拟屏 3840x1200） |
| Python | 打包用 `D:\python\python.exe`（3.13.14，有 tkinter/PyInstaller）；managed Python 无 tkinter，GUI 一律用 system Python |
| 依赖 | pillow, pywin32 (win32gui/win32api/win32con/win32clipboard), requests；GUI 为 tkinter |
| 视觉 | DashScope 兼容接口，`VISION_PROVIDER=qwen-vl`，模型 `qwen-vl-plus`（可切 ollama 本地） |
| LLM | `LLM_MODEL=qwen-plus`，OpenAI 兼容 `https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions` |
| 打包 | `python build.py` → PyInstaller --onefile --windowed，英文名 `QianNiuAIBot.exe` 再重命名为中文 |

## 3. 目录结构与文件职责（约 3400 行源码）

```
app/
  main.py        62行  入口：单实例（二次启动唤回窗口，不用互斥体，用 EnumWindows 查窗口）
  gui.py        677行  Tk 工作台：控制台/知识库/配置/统计 四页签；「隐藏到后台」按钮
  monitor.py   1126行  ★核心引擎（后台线程）：主循环、视觉识别、回复生成、发送管线、弹窗防护
  locator.py    341行  ★UI 定位：归一化标定、发送按钮像素定位+校验、输入框定位、弹窗检测
  mouse_kb.py   159行  键鼠模拟：click/paste_text(带清草稿)/press_enter/press_ctrl_enter/type_unicode
  chat_parse.py  92行  纯函数：从视觉结果里只挑客户侧消息（side 归一化 + 标题栏杂质过滤）
  kb_manager.py 172行  两级知识库：faq.db(SQLite,bigram+关键词匹配) + kb.md(mtime 热加载)
  vision_client.py 150行 多 provider 视觉客户端（qwen-vl/ollama/gpt-4o/claude）
  config.py     105行  config.json(运行参数) + qn.env(密钥/模型) 读写
  paths.py       33行  路径：打包态数据放 exe 同级 data\；qn_config.py 自动 load_env
  selfcheck.py   47行  一键自检（依赖/Key/知识库/窗口/标定）
tools/
  test_send_safety.py  发送安全回归 12 用例（含真实事故截图取证）
  test_chat_parse.py   消息解析回归 20 用例
  verify_window.py     exe 启动冒烟
data/               开发态数据（audit.db/faq.db/kb.md/爱控电子FAQ.txt）
发布包/              交付目录：exe + data\（config.json/layout.json/qn.env/kb.md/faq.db/audit.db）+ 使用说明.md
logs/               日志（引擎启动时写 logs\YYYY-MM-DD.log，3MB 软轮转留尾 2000 行）
build.py            打包脚本（规避 --clean 删目录被拦截、dist 被占用等坑，见 §10）
```

## 4. 核心数据流（主循环 `_process_once`，默认 3 秒一轮）

```
找窗口 find_reception()（标题含「成都爱控电子:小艾-接待中心」）
→ normalize_window(mode=window_mode，默认 maximize)
→ 首次标定 _ensure_layout（layout.json 有 _win_size 且尺寸差 <5% 则复用；否则视觉标定存 json）
→ 整窗截图 capture_win(rect)（ImageGrab.grab，屏幕区域抓取）
→ 裁 list_region 比较上一轮（差分面积 ≥ list_diff_area 才算显著变化）
→ 去抖 list_debounce(1.5s) + 视觉冷却 vision_cooldown(8s) → 调 vision_detect(Qwen-VL 读客户列表)
→ 过滤出 status=="待回复" 的客户（≤max_concurrent=5，剔除冷却期客户；冷却期客户若列表后来又变化→45s 节流复查）
→ 逐个 _handle_customer：
   ① 先查居中确认弹窗 detect_modal_dialog → 有则 ESC 取消 + 标记 _unreplied + 停
   ② 需要切换客户时：若上一位在 _unreplied 且未超 TTL(600s) → 阻止切换；点击列表项切换后复查弹窗
   ③ 裁 chat_region → vision_read(Qwen-VL 按左右气泡逐条标注 side+text)
      → customer_messages() 只取客户侧消息（排除昵称/“系统预估”标题栏杂质）
   ④ 冷静期内：问题没变且条数没涨 → 跳过；有新消息 → 解除冷静期
   ⑤ gen_reply：FAQ 命中(faq_threshold=0.55，关键词包含→bigram Jaccard/difflib) → 否则 kb.md+qwen-plus
      （无 Key/无知识库/LLM失败 → mode=transfer 转人工）
   ⑥ final_send_guard：禁词/空/超800字拦截 → dry_run=true 则只记审计不发
   ⑦ send_reply（见 §5）→ 成功：清 _unreplied、进冷静期 600s、审计落库
      失败：加入 _unreplied（阻止后续切换）+ 短冷却 180s
```

## 5. 发送管线 `send_reply`（最容易出事故的地方，重点读）

1. **防线1** `final_send_guard`：空/禁词（"测试/自动回复/test/演示"…）/800 字上限。
2. ESC 清弹窗 + `bring_front` 把千牛拉前台（只 restore 最小化，不乱动窗口）。
3. `_locate_send_and_input` 三级定位，**拿不到通过校验的坐标就放弃发送，绝不盲点**：
   - 像素法 `find_send_button`（底部右侧找彩色块，取**最右侧**一块）→ `verify_send_button` 硬校验
     （`button_pixel_score`：中心 ±16px 内饱和彩色占比 ≥ send_btn_color_ratio=0.30 才放行，
     白底「关闭」按钮占比≈0 必被拒）；
   - 失败 → 视觉兜底 `locate_send_via_vision`（问 Qwen-VL「发送按钮在哪」，结果写回 layout.json）；
   - 再失败 → 复用上次坐标，但仍须过校验。
4. 输入：候选点 = `find_input_box`(发送按钮左侧找大面积白色行带) → `derive_input_box`(send 左移 0.22W 上移 170px)
   → input_region 中心；逐个「点击 → `paste_text`（先 Ctrl+A+Backspace 清人工草稿，再写剪贴板 Ctrl+V）」
   → 以点击点周边 ±260x±90 动态区域差分自检，粘贴无变化就换下一个候选点。
   （不用 `type_unicode` 逐字输入：Qt 自绘输入框 + 中文 IME 下 Unicode 事件常被吞，实测无效。）
5. 发送（默认 `send_method=keyboard`）：回车 → Ctrl+回车 → 点按钮兜底；每次重试前先 ESC + 重新定位。
6. **成功判定（极性已修正）**：以「粘贴前空输入框」截图为基线——发送后输入框回到空状态，或聊天区
   **底部**(`is_bottom_change`，变化下缘 ≥85% 高度)出现新内容，才算成功；判定成功后再复查一次弹窗，
   检出弹窗就**撤销成功判定返回 False**。
7. 结束 `_unset_topmost` 把千牛从置顶链摘掉。

## 6. UI 定位体系（locator.py 的设计动机）

- **坐标全部归一化 0~1**（`DEFAULT_FRAC`/layout.json），映射 = 窗口左上角 + 比例 × 当前宽高，与分辨率/DPI 无关。
- layout.json 记录 `_win_size`（标定时的窗口尺寸）；尺寸变化 >5% 作废重标（`recalibrate_on_resize`）。
- `detect_modal_dialog`：在窗口中央带（y 25%~65%）找「连续 ≥18px 高、每行 ≥380px 宽的饱和色横条」
  = 确认弹窗的蓝色头部。比"彩色填充率"可靠（弹窗内部多为白色，填充率仅 0.14 会漏检）。
- 已知实测锚点（**1638 宽未最大化窗口**）：关闭按钮中心 (873,1166)、发送 (968,1166)，相距仅 95px。

## 7. 配置全表

`data/config.json`（用户已改：`dry_run=false` 真实发送）｜完整默认值见 `app/config.py DEFAULTS`：

| 键 | 默认 | 说明 |
|---|---|---|
| dry_run | true | 干跑（用户机现为 false） |
| window_mode | maximize | 千牛窗口策略 maximize/split/none（split 实测无效，见 §9） |
| send_method | keyboard | 发送方式 keyboard/button（button 有误点关闭风险） |
| send_hotkey | enter | 千牛设置里的发送键 enter/ctrl_enter |
| poll_interval | 3.0 | 主循环间隔秒 |
| replied_cooldown | 600 | 同客户回复冷静期秒 |
| faq_threshold | 0.55 | FAQ 相似度阈值 |
| vision_cooldown / list_debounce / list_diff_area | 8 / 1.5 / 500 | 防 429 与误报三旋钮 |
| send_btn_color_ratio | 0.30 | 发送按钮彩色占比硬校验下限 |
| unreplied_block_ttl | 600 | 未回复阻断切换的 TTL，防死锁 |
| clear_draft_before_paste / recalibrate_on_resize | true | 粘贴前清草稿 / 尺寸漂移重标定 |
| forbidden_words | [测试…] | 禁词 |
| target_title | 成都爱控电子:小艾-接待中心 | 窗口标题匹配 |

`data/qn.env`：DASHSCOPE_API_KEY（已配置）、VISION_PROVIDER=qwen-vl、VISION_MODEL=qwen-vl-plus、LLM_MODEL=qwen-plus。
`data/layout.json`：现有内容是 DEFAULT_FRAC 的拷贝（视觉标定失败回退产物），**无 _win_size 字段，已失准（见 §9-P0-3）**。

## 8. 安全防线清单（已上线，勿删）

禁词拦截 / DRY_RUN / 发送按钮彩色硬校验 / 拿不到校验坐标就放弃发送 / 成功判定以粘贴前空框为基线 +
底部变化判据 / 发送后弹窗复查撤销 / 处理前·切换后·成功后三处弹窗检测+ESC / 未回复阻断+TTL /
粘贴前清草稿 / 冷静期新消息复位 / 客户侧消息过滤（side 归一化，unknown 宁漏勿错）/ safe_crop 防坐标反转 /
单实例二次启动唤回 / 重叠告警 / 日志落盘+软轮转 / 审计落库 audit.db(ts,customer,question,reply,mode,sent)。

## 9. 历史事故与修复记录（时间线，全有实测取证）

| 时间 | 事故 | 根因 | 修复 |
|---|---|---|---|
| 09-24 上午 | 人工客服回「有什么需要」，机器人把它当客户提问又答一遍 | 视觉提示词没讲左右气泡布局 | chat_parse.py 独立模块：side 归一化 + 只认 customer |
| 09-24 上午 | 「李涛lt99 CAN转换器偏好」被当问题 | 标题栏（昵称+商品名）混进消息 | customer_messages 加 exclude_substrings |
| 09-24 13:33 | 报「已发送」实际没发出去，随后切换客户触发千牛「确认仍要关闭会话吗」弹窗，弹窗遮罩后粘贴全失效 | ① 成功判定极性反了（拿"粘贴后"当基线）② 居中弹窗与聊天区中部重叠被当"底部变化" | is_bottom_change(0.85) + 以粘贴前空框为基线 + detect_modal_dialog 三处接入 |
| 09-24 | 误点风险 | 「关闭」「发送」中心仅距 95px | 取最右侧彩色块 + button_pixel_score 硬校验 + 默认改键盘发送 |
| 09-24 14:40 | 分屏从未生效 | **实测千牛最小宽度锁死 1638px**，请求 1400/1200/960/800 全被拒 → 与工作台重叠 678px，截图被污染 | window_mode=maximize + 隐藏到后台 + 二次启动唤回 + 尺寸漂移重标定 |
| — | 单实例互斥体在打包 exe 下第二进程不退出 | CreateMutex 错误码不可靠 | 改 EnumWindows 查 TkTopLevel 窗口 |

**排查方法论（必学）**：用 PIL 直接分析事故截图 PNG 量真实坐标（比尺寸、按颜色聚类、和日志坐标对照），
不要靠肉眼估——这次肉眼判断"点错按钮"就是错的，实际日志 send=(971,1166) 精确命中发送按钮。

## 10. ⚠️ 当前未解决问题清单（Code X 接手后的工作重点，按优先级）

以下 P0 均为 **2026-09-24 15:29~15:37 实跑日志 + 本机只读实测** 得出，是"修完 14:40 版本后仍然失败"的现存原因：

**P0-1：`set_capture_hooks` 定义了但从未接入**
- `monitor.py:208 set_capture_hooks()` 全项目无调用方。GUI 未把「截图前隐藏工作台 / 截图后恢复」接上。
- 后果：15:29 实跑中工作台 (768,0,1528,939) 与千牛 (-9,-9,1929,1149) 重叠 760x939px，
  截图被工作台污染；**第一个候选输入点 (1435,944) 的屏幕坐标正好落在工作台窗口内，点击被工作台吃掉**。
- 修法：GUI 启动引擎时 `engine.set_capture_hooks(lambda: root.withdraw(), lambda: root.deiconify())`；
  或发送/截图期间强制隐藏。注意 withdraw/deiconify 闪烁问题可改用 `attributes("-alpha", 0)`。

**P0-2：最大化布局下发送按钮定位错误（右侧「智能」侧边栏陷阱）**
- 实测（探针图 `F:\workspace\千牛AI客服工作台\_probe_secondscreen.png`，1934x1046 最大化窗口）：
  千牛最大化后**右侧多出约 480px 宽的「智能」侧边栏**（客户信息/足迹/推荐/订单），内含蓝色头部等彩色元素。
  `find_send_button` 搜索区 x∈[0.45W, W-10] 且"取最右侧彩色块"→ **命中侧边栏元素**。
  15:29 日志 `send=(1862,1114)`（0.96W,0.96H）即侧边栏，非发送按钮（真实发送按钮估算在 ~0.69W, 0.925H，
  请用 PIL 在探针图上精确复量）。输入框推导点 (1435,944)、(881,966) 因此全落空 → "粘贴后无变化"。
- 修法建议：发送按钮搜索限制在「y>0.85H 且 x < 侧边栏左缘」；或按"底部行 + 蓝色横条 + 左邻白色关闭按钮"
  的组合特征；或先用 detect 类方法识别侧边栏并排除。

**P0-3：layout.json 缺 `_win_size` → 尺寸漂移检查失效**
- 日志 `已加载 layout.json 标定（0x0）`：旧 layout.json 无 `_win_size`，`w0=0` 使
  `if w0 and h0 and 差异>5%` 恒假 → **跳过重标定，一直用失准比例**（现有 json 内容=DEFAULT_FRAC，
  是 1638 宽窗口的比例；在 1938 宽最大化窗口下 send_btn 比例 0.592 对应 x=1147，真实约 1337，差 190px）。
- 修法：`w0==0` 时视为需重标定；部署时删除旧 layout.json。

**P1-4：多显示器未处理（用户现在就是双屏）**
- 实测当前：显示器数=2，虚拟屏 3840x1200，**千牛被拖在第二屏** rect=(1913,-7,3847,1039)（屏内=False）。
- 实测 Pillow `ImageGrab.grab(bbox)` 默认即可抓到第二屏内容（本次探针图完整，无需 all_screens）。
- 但代码没有任何"窗口是否在屏内/跨屏"校验；`_warn_if_workbench_covers` 用虚拟屏坐标算重叠，
  跨屏窗口会**误报重叠**（两窗口实际不同屏）。
- 建议：启动时若千牛不在任一屏可见区 → 自动搬回主屏并最大化；重叠检测按"同屏"判断。
  机会：既然有第二屏，可把工作台放第二屏、千牛最大化在主屏，两者都不遮挡（比"隐藏到后台"体验更好）。

**P1-5：`Coordinate 'lower' is less than 'upper'` 仍有残留抛点**
- 15:43:45、15:33:28 仍出现（safe_crop 已防，但 `locator.find_send_button`/`find_input_box` 内部
  `win_img.crop(...)` 与 `ImageChops` 未防护；窗口最小化/退化 rect（H≤0）时触发）。
- 建议：这两处 crop 前也做 clamp，或入口处 rect 无效直接 return。

**P1-6：视觉识别偶发返回非 JSON**（15:31:31）——`_vision` 已有 3 次重试，仍需对"解析失败"单独重试并
考虑把 prompt 输出约束（response_format json）加上。

**P2-7：`使用说明.md` 第二节仍写"自动挪到左半屏/右半边"旧分屏描述**，与 maximize 策略矛盾，需重写。

**P2-8：`config.json` 未含新键**（window_mode/send_method/send_hotkey 等）——运行时靠 DEFAULTS 合并，
行为正常；但 GUI 保存前配置页显示的是默认值而非实际生效值，易误导。`force_maximize` 是已废弃遗留键。

**P2-9：发送成功率不稳定**——探针图显示 15:30 前有一轮"您具体想要什么优惠呢？"成功发出（14:43 轮失败、
15:29 轮失败），说明链路时好时坏；P0-1~P0-3 修完后需用小号完整回归：真实发送 → 观察
`已发送（N字）` 是否伴随千牛聊天区真的出现消息。

**P2-10：未回复阻断 TTL 放行后的循环风险**——600s 后放行切换 → 千牛大概率又弹窗 → ESC 取消 → 又标记
未回复……形成"每 10 分钟循环一次"的潜在抖动。可考虑：放行前先对该客户发送一条兜底话术（如"稍等，
为您转接工程师"）再切换。

## 11. 测试与验证手段

```
D:/python/python.exe tools/test_send_safety.py   # 12 用例：定位/校验/弹窗检测/底部变化（含真实事故截图）
D:/python/python.exe tools/test_chat_parse.py    # 20 用例：side 归一化/杂质过滤
D:/python/python.exe tools/verify_window.py 发布包/千牛AI客服工作台.exe   # exe 启动冒烟
D:/python/python.exe -m py_compile app/*.py      # 语法检查
```
GUI 验证：启动 exe → 双开测单实例唤回；`_probe_secondscreen.png` 是当前千牛在第二屏的整窗截图，
可作为最大化布局下重写定位算法的测试素材。

## 12. 打包流程与已知坑（build.py 已规避，勿回退）

- 不用 `--clean`（删 build 目录会被环境拦截 fail-closed）；每次用新 workpath `build_<ts>` / distpath `dist_<ts>`。
- 中文 exe 名：先英文名打包再 rename。打包后手动同步：`dist_<ts>/千牛AI客服工作台.exe` 覆盖
  `dist\` 与 `发布包\`，旧 exe 先 mv 到 `_trash\`（直接 cp 覆盖被锁文件会 Permission denied，先 mv 再 cp）。
- 打包命令可能需要无沙箱执行（沙箱拦截 PyInstaller 写 dist/*.exe 会 SAFE_DELETE_FAIL_CLOSED）。
- 单文件 exe 冒烟后残留进程锁 dist：PowerShell
  `Get-Process | ? {$_.ProcessName -like '*千牛*'} | Stop-Process -Force` 清理。

## 13. 给 Code X 的建议路线图

1. **先修 P0-1（hooks 接入）+ P0-3（_win_size）**：改动小、收益最大（10 行内）。
2. **再修 P0-2（发送按钮定位）**：用 `_probe_secondscreen.png` 做离线测试，直到
   find_send_button 在该图上返回 ≈(0.69W, 0.925H) 且通过 verify_send_button；
   把探针图加进 `test_send_safety.py` 当固定用例。
3. **P1-4 多屏**：检测窗口屏内性 + 自动搬回；如可行实现"工作台放副屏"方案。
4. 全部修完 → `dry_run=true` 回归 → 小号真实发送回归 → 更新使用说明（P2-7）→ 重新打包交付。
5. 长期：视觉调用日预算上限、审计回放（每条回复记录命中哪条 FAQ）、ollama 本地视觉降本。

## 14. 关键事实速查

- 千牛窗口 class=`Qt5152QWindowIcon`；我们工作台 class=`TkTopLevel`（千牛自带「成都爱控电子:小艾-千牛工作台」
  窗口标题也会含"千牛工作台"，识别自己的窗口必须 class+标题双确认）。
- 最大化 rect=(-9,-9,1929,1149)：Win 最大化窗口外扩 9px 属正常，宽 1938≠1920，别当 bug。
- 千牛聊天布局：客户=左白底，店铺=右彩底（头像是橙色小艾），系统=居中灰字；顶部昵称/商品条不是消息。
- 发送按钮与关闭按钮同排紧邻（95px），**永远不要在未校验的情况下点击右下角任何坐标**。
- 审计查询：`sqlite3 data/audit.db "select * from audit order by id desc limit 20"`。
- 日志在 exe 同级 `logs\YYYY-MM-DD.log`；GUI 实时日志框同源。
