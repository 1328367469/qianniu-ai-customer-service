# Windows 自动化层选型

## 结论

Windows MCP/Computer Use 可以完成千牛的窗口激活、控件读取、输入和点击，但它更适合诊断、验收和人工辅助，不适合作为交付给客户电脑上的唯一运行时依赖。它依赖宿主工具的会话和授权，无法随项目一起稳定打包成客户侧服务。

当前项目采用同一套 Windows UI Automation 语义的本地实现：`uiautomation + Win32`。千牛讲述人模式暴露了稳定的 AutomationId，当前已验证可直接读到买家昵称、消息正文、输入框和“发送”按钮：

- `...ReceptionListView.receptionListWidget`：正在接待列表
- `...plainTextEdit`：聊天输入框
- `...sendMsg`：发送按钮
- `...msgDisplayWidget` / `J_msgContainer`：聊天记录

## 分层策略

1. UIA 控件定位：主通道，不依赖屏幕分辨率和鼠标坐标。
2. Win32 激活与键盘事件：只在 UIA Click 未触发真实发送时兜底，并在发送后校验输入框清空和消息出现。
3. 视觉/OCR：只在 UIA 无法提供消息正文时启用，按截图哈希去重，避免持续调用模型。
4. Windows MCP/Computer Use：用于现场诊断、截图、控件树验收，不写入客户运行时依赖。

## 发送安全门

发送必须满足：千牛窗口前台、输入框回读非空、发送按钮可用；发送后稳定回读为空且聊天记录出现新客服消息。重复消息风控弹窗只允许“返回修改”，禁止自动点击“继续发送”。
