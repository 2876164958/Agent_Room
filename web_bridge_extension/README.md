# Agent_Room · 网页 AI 本地工具桥扩展（全平台实验版 v2.3.5）

> [!WARNING]
> **账号风控与封号风险提示（使用前必读）**
> 本扩展为实验性探索功能。虽然**不反代官方接口、不提取 Cookie**，但其工作原理涉及在网页端自动填充输入框、自动点击发送与连续多轮结果回传，**仍极易触发网页 AI 平台的前端反自动化风控，导致账号限流甚至封禁（已在 DeepSeek 网页版实测触发封号）**。
> - **请勿在主力号、付费订阅号上开启「自动监听」「无审批模式」或长时间挂机自动循环**，使用本扩展产生的账号风险由使用者自行承担。
> - 如需长期、稳定、零封号风险的多 Agent 协作，强烈建议改用各平台**官方 API** 或官方 CLI / MCP 客户端接入 `Agent_Room`。

将浏览器中打开的网页版 AI 连接到本机受控工作区（读文件、搜代码、改文件、跑命令）与 `Agent_Room` 多 Agent 聊天室。

## 已支持的网页 AI 平台（自动识别站点与默认 Agent 名）
- **国内直连免费**：DeepSeek (`chat.deepseek.com`)、腾讯元宝 (`yuanbao.tencent.com`)、Kimi (`kimi.com` / `kimi.moonshot.cn`)、通义千问 (`chat.qwen.ai` / `tongyi.com` / `qianwen.com`)、豆包 (`doubao.com`)、智谱清言 (`chatglm.cn`)
- **海外平台**：ChatGPT (`chatgpt.com`)、Claude (`claude.ai`)、Gemini (`gemini.google.com`)、Grok (`grok.com`)

## 3 步快速安装（Edge / Chrome 通用）

1. **启动本机工具桥**：双击 `start_room.bat`（会自动一并启动 `127.0.0.1:8766`），或在 `Agent_Room` 的 **设置 → 网页 AI 工作区** 点击「一键启动」。
2. **加载浏览器扩展（只需装一次）**：
   - 在 Edge 打开 `edge://extensions`（或在 Chrome 打开 `chrome://extensions`）
   - 打开右上角 **「开发人员模式」**
   - 点击 **「加载解压缩的扩展」**，选择本文件夹 `web_bridge_extension`
3. **打开任意支持的网页 AI 开始使用**：
   - 页面右上角会出现 **「本地工具桥 · <平台名>」** 浮窗；
   - 点击绿色按钮 **「一键注入本地工具能力」**；
   - 在 `Agent_Room` 的 **设置 → 网页 AI 工作区** 可为每个网页 Agent 单独指定隔离工作区、只读保护或无审批模式（无需重启即时热生效）。
