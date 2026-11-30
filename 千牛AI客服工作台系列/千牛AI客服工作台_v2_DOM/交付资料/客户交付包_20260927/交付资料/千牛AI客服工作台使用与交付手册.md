# 千牛 AI 客服工作台使用与交付手册

版本：v2 DOM/UIA 版  
适用入口：`千牛AI客服工作台.exe`  
交付对象：淘宝/千牛店铺客服运营人员和实施人员

## 一 这套平台做什么

平台运行在 Windows 本机，通过千牛“讲述人模式”提供的 UI Automation 控件读取当前接待会话、识别买家消息、读取最近上下文，并按 FAQ、商品信息、ERP 数据和 DeepSeek 生成回复。发送后必须确认消息气泡出现；未确认发送成功时保持当前会话，不切换客户。

平台的业务目标是尽量在 30 秒内完成一条消息的识别和发送，从而满足淘宝三分钟响应要求。实际响应速度取决于千牛窗口、视觉后端、网络和模型服务状态。

## 二 客户电脑首次安装

1. 使用 Windows 10/11 64 位电脑，安装并登录千牛 PC 客户端。
2. 在千牛中开启“讲述人模式”，进入接待中心，并保持窗口正常显示。
3. 将本目录完整复制到客户电脑，不要只复制 EXE。`data`、`app`、`logs` 和 `src` 是运行所需的配套目录。
4. 日常只双击 `千牛AI客服工作台.exe`。不要同时启动旧版 EXE、诊断版或多个工作台实例。
5. 首次启动后点击“一键自检”，确认千牛窗口、当前客户、输入框和发送按钮均可访问，再点击“启动监控”。

客户可以把工作台窗口拖到第二屏；平台发送时会临时激活千牛窗口，发送确认后恢复用户原来的窗口。

## 三 工作台界面

### 实时日志

显示启动、自检、识别、FAQ 命中、ERP 查询、模型调用、输入、发送和发送确认结果。长期运行以 `logs/dashboard.log` 和 `logs/v2_audit.jsonl` 为准。

### 模型/ERP配置

用于配置 DeepSeek、FAQ 智能润色、ERP 查询、商品链接浏览器解析和视觉后端。密钥和访问令牌输入框会掩码显示。

### FAQ知识库

用于查看、新增、更新和导入 FAQ。建议先用 FAQ 固定事实，再用 DeepSeek 优化语气，不要让模型自行编造库存、价格或承诺。

## 四 标准配置说明

配置文件：`data/v2_config.json`。以下是交付时的标准字段：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| `browser_url` | `https://workbench.taobao.com/` | 千牛网页工作台地址，仅用于浏览器探针/登录环境 |
| `profile_dir` | `data/browser_profile` | 浏览器自动化会话目录 |
| `hard_timeout_seconds` | `30` | 单条消息硬超时，超时保持会话锁定 |
| `model_timeout_seconds` | `8` | DeepSeek 调用超时 |
| `polish_faq` | `true` | 是否用 DeepSeek 优化 FAQ 语气 |
| `deepseek_base_url` | `https://api.deepseek.com` | DeepSeek API 地址 |
| `deepseek_model` | `deepseek-chat` | 使用的模型名称 |
| `erp_enabled` | `false` | 是否启用 ERP 查询 |
| `erp_base_url` | 空 | ERP 服务地址 |
| `erp_lookup_path` | `/customer/lookup` | ERP 客户查询路径 |
| `erp_customer_param` | `nickname` | ERP 客户查询参数名，主键是买家旺旺昵称 |
| `erp_timeout_seconds` | `3` | ERP 请求超时 |
| `product_browser_enabled` | `true` | 是否尝试浏览器打开商品链接读取 DOM |
| `product_link_timeout_seconds` | `2.5` | 商品链接解析超时 |
| `product_catalog` | `data/product_catalog.json` | 本地商品目录 |
| `vision_provider` | `qwen-vl` | 图片/无文本消息视觉后端 |
| `vision_timeout_seconds` | `8` | 视觉识别超时 |
| `poll_interval_seconds` | `1` | 监控轮询间隔 |
| `max_context_messages` | `10` | 发送给模型的最近上下文条数 |
| `send_verify_timeout_seconds` | `3` | 发送气泡确认超时 |
| `repeat_suppression_seconds` | `180` | 同一问题重复抑制时间 |
| `persist_guard_across_restart` | `true` | 重启后继续使用重复发送保护 |
| `require_foreground_for_send` | `true` | 发送前要求千牛处于前台 |

`deepseek_api_key` 和 `erp_api_token` 不建议直接写入公开配置文件。优先写入 `data/qn.env`，格式如下：

```text
DEEPSEEK_API_KEY=你的DeepSeek密钥
ERP_API_TOKEN=你的ERP令牌
VISION_PROVIDER=qwen-vl
```

不要把 `qn.env` 上传到公共网盘、代码仓库或交付给无关人员。

## 五 FAQ 文件标准

默认文件：`data/爱控电子FAQ.txt`。文件必须使用 UTF-8 编码，每行一条记录：

```text
问题|标准回复|关键词1,关键词2|分类
```

示例：

```text
有货吗|亲，主力型号现货充足，付款后当天或次日发货；定制型号请先确认库存。|有货,现货,库存|库存发货
什么时候发货|现货当天18点前付款当天发出，之后次日发出；定制型号3-5天备货。|发货,多久发货|库存发货
```

编写要求：

- 问题和标准回复不能为空。
- 关键词用英文逗号分隔，不要使用换行。
- 回复只写已经确认的事实，不写无法保证的承诺。
- 库存、价格、订单状态等实时信息应交给 ERP 查询，不要在 FAQ 中写死。
- 同一个问题导入时会覆盖旧记录；无效行会记录 `FAQ-IMPORT-002`。
- 修改后点击“导入FAQ文件”或直接替换文件，再重启监控验证。

## 六 ERP 接入标准

ERP 应提供只读 HTTP 接口，主查询键是买家旺旺昵称，不是商品 ID：

```text
GET https://你的ERP地址/customer/lookup?nickname=李涛lt99
Authorization: Bearer 你的ERP令牌
```

推荐返回字段：

```json
{
  "nickname": "李涛lt99",
  "order_no": "订单号",
  "orders": [],
  "purchase_history": [],
  "after_sales": [],
  "shipping_address": "收货地址",
  "phone": "联系电话",
  "inventory": {"sku": "AQMD4820", "available": 12},
  "tags": ["老客"]
}
```

配置步骤：填写 ERP 地址、查询路径、客户参数名和令牌，选择“ERP查询开关：启用”，保存配置并重新启动监控。平台只在订单、物流、库存、购买记录、退款、售后等问题出现时查询 ERP；超时或失败时继续使用 FAQ 和安全兜底，不阻塞回复。

地址和手机号在进入模型和日志前默认脱敏。ERP 必须提供最小权限的只读账号，不允许客服机器人写入订单或修改库存。

## 七 商品链接处理

平台只接受淘宝/天猫白名单域名。客户先发商品链接、后问价格或库存时，系统会扫描最近上下文中的链接。

处理顺序：

1. 校验域名并提取商品 ID。
2. 尝试用浏览器打开详情页，读取标题、价格、参数和页面文本。
3. 页面被登录态或风控拦截时，查询 `data/product_catalog.json`。
4. 如已启用 ERP，再查询库存和客户订单关联。
5. 将结果和最近对话一起交给 DeepSeek 生成回复。

商品目录示例：

```json
{
  "1070413511352": {
    "title": "USB转CAN转换器，USB-CAN双通道，CAN总线调试适配器",
    "category": "USB-CAN/CAN总线调试设备",
    "parameters": {"price_reference": "以商品页面实时价格为准"}
  }
}
```

## 八 自动回复工作流

```text
发现新消息
→ 读取客户昵称和最近上下文
→ 区分买家消息与店铺消息
→ 提取商品链接和客户意图
→ 按需查询 ERP
→ FAQ 匹配或 DeepSeek 整理上下文
→ 填充输入框
→ 确认输入框有文字
→ 点击发送
→ 确认新消息气泡出现
→ 仅发送确认后允许切换客户
```

任何一步失败，平台都会保持当前会话，不切换客户，并写入错误编号。单条消息超过 30 秒时发送兜底话术或保持锁定，避免队列被卡死。

## 九 日志和常见错误

| 错误编号 | 含义 | 处理方法 |
| --- | --- | --- |
| `SELF-CHECK-001` | 千牛控件不可访问 | 确认千牛已登录、讲述人模式已开启、窗口可见 |
| `VISION-001` | 视觉后端未配置 | 配置 Ollama 或千问视觉后端 |
| `DOM-FILL-001` | 输入框填充未确认 | 保持千牛前台，重新自检 |
| `SEND-BTN-001` | 发送按钮未触发 | 检查千牛窗口是否被遮挡或弹窗拦截 |
| `SEND-VERIFY-001` | 发送后未发现消息气泡 | 不要手动切换客户，检查千牛网络和当前会话 |
| `ERP-LOOKUP-001` | ERP 查询失败 | 检查地址、令牌、昵称参数和 ERP 网络 |
| `LLM-001` | DeepSeek 调用失败 | 使用 FAQ/兜底回复，检查密钥和网络 |
| `FAQ-IMPORT-002` | FAQ 没有有效行 | 按“问题|答案|关键词|分类”格式修正 |
| `SLA-001` | 超过 30 秒 | 查看模型、视觉或 ERP 是否超时 |

## 十 交付验收清单

- [ ] 客户已登录千牛并开启讲述人模式。
- [ ] 只保留并使用 `千牛AI客服工作台.exe`。
- [ ] 一键自检通过。
- [ ] FAQ 文件可正常导入。
- [ ] 发送“你好”，能在 30 秒内收到回复。
- [ ] 发送“有货吗”，FAQ 回复内容正确。
- [ ] 先发商品链接再问库存，能识别商品 ID 或本地目录。
- [ ] 发送订单/购买记录问题时，ERP 日志显示按昵称查询。
- [ ] 人为遮挡发送按钮时，平台不会切换客户。
- [ ] 重复发送相同问题时，180 秒内不会反复发送。
- [ ] `logs/dashboard.log`、`logs/v2_audit.jsonl` 持续写入。

## 十一 维护建议

每次修改 FAQ、ERP 接口、DeepSeek 模型或视觉后端后，都要重新执行一键自检和测试账号闭环测试。交付时保留本手册、FAQ、`data/product_catalog.json` 和配置备份；不要交付包含真实密钥的 `qn.env` 副本。
