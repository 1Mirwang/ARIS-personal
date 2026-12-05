# SuperARIS 的 Orca 工作台

本版包含 SuperARIS 运行时、Windows Orca 面板、角色线路路由插件，以及三角色 Idea 评审技能。运行时源自 [SuperARIS](https://github.com/wanshuiyin/SuperARIS/tree/bbfecd3)，沿用上游的 MIT 许可与署名。

## 安装

准备 Git、Python 3.11+ 和 Orca 1.4.290 或更新版本。使用 AI Ping 的原生工程对话时，先在 Orca 中确认已识别 Claude Code。然后在克隆的仓库根目录运行以下命令。

```powershell
.\superaris\orca\install.ps1 -InstallIdeaSkill
```

安装脚本在 `superaris/.venv` 创建 Python 环境，安装 SuperARIS 并注册面板和路由插件。`-InstallIdeaSkill` 会为 Codex 和 Claude Code 安装全局 `aris-idea-proposal` 技能，已有同名技能会保留。仅准备 Python 环境可运行 `.\superaris\orca\install.ps1 -PrepareOnly`。

Orca 面板默认从此仓库根目录加载 ARIS 技能。已有团队会使用其绑定的 ARIS 目录，也可用 `SUPERARIS_ARIS_REPO` 显式指定完整的 ARIS 检出目录。创建团队时，在面板选择论文资料所在的独立项目目录。

## 在 Orca 中开始

1. 在 Orca 状态栏点击 **SuperARIS**，在 **研究团队** 选择项目目录。对于新目录，启动时会创建工作台状态。
2. 在三张角色卡里选择供应商和模型。已有团队的工程或研究与写作角色可测试新线路并单独应用。
3. 在 **API 管理** 保存共享 API，或在角色的高级设置中保存专用 API。工程默认提供 **AI Ping · Claude Code**，使用 `https://aiping.cn/api/v1/anthropic` 和 `MiniMax-M4`。填入自己的 AI Ping Key 后即可测试。选择这条线路的角色工具权限由 Orca 原生 Claude 输入框管理。
4. 在主控会话中调用 `aris-idea-proposal`。主控准备一套共享检索资料，三个角色分别提案，每份提案由另外两人交叉评审。三人独立投票决定通过、修订、补检索或请人审，主控可以记录理由行使否决权。通过后由 Writer 作为 PI Writer 整理定稿。

ChatGPT 官方订阅使用 Orca 的 Codex 登录。Gemini 官方订阅使用 Orca 的 Antigravity Google 账号登录。其余兼容中转线路可通过 Pi 使用，面板也支持为新团队选择 Orca 终端。已有工程线路可在主控和工程空闲时应用，SuperARIS 会验证新会话并更新角色绑定。

API 配置保存在 Windows 用户的 `%LOCALAPPDATA%\SuperARIS-Orca\api-profiles`，Key 使用 Windows DPAPI 加密。新设备需要在面板填写自己的 Key 和登录订阅。项目进度写入各论文目录的 `.aris/`。

也可以在仓库根目录运行 `.\superaris\.venv\Scripts\pythonw.exe .\superaris\orca\control.py`，打开独立配置界面。

## 目录

| 路径 | 用途 |
| --- | --- |
| `orca-panel/` | 项目和角色设置面板 |
| `orca-router/` | Orca 终端角色线路路由 |
| `bridge.py`、`native_chat.py`、`claude_route.py`、`role_switch.py` | 本地配置、原生聊天和角色切换 |
| `aris-idea-proposal/` | 全局 Idea 评审技能和工作流状态脚本 |

更新适配版时，从发布仓库拉取更新后重新运行安装脚本。SuperARIS 的内置更新命令跟踪原版上游。
