# SuperARIS 的 Orca 工作台

本版包含 SuperARIS 运行时、Windows Orca 面板、角色线路路由插件，以及三角色 Idea 评审技能。运行时源自 [SuperARIS](https://github.com/wanshuiyin/SuperARIS/tree/bbfecd3)，沿用上游的 MIT 许可与署名。

## 安装与升级

在 Windows 上准备 Git、Python 3.11+、Node.js 和 Orca 1.4.290 或更新版本。先在 Orca 中确认能找到要使用的 Codex、Claude Code、Pi 或 Antigravity。自定义 API 的团队原生聊天需要 Pi。安装时请保持 Orca 运行。

在仓库根目录运行以下命令。

```powershell
.\superaris\orca\install.ps1 -InstallIdeaSkill
```

脚本在 `superaris/.venv` 安装运行时，注册 SuperARIS 面板 1.12.0 和路由插件 1.3.7。两个插件均为本机可信工作进程。面板使用 `workspace:read` 读取当前工作区及项目列表。仅准备 Python 环境时可加 `-PrepareOnly`。

`-InstallIdeaSkill` 会为 Codex 和 Claude Code 安装全局 `aris-idea-proposal`。脚本保留已有同名技能。升级时，先将 `~/.agents/skills/aris-idea-proposal` 和 `~/.claude/skills/aris-idea-proposal` 中已有的自定义版本备份至技能目录外，移开旧版后再运行上面的命令。更新本适配版请先拉取此仓库，SuperARIS 的内置更新命令跟踪原版上游。

## 工作台

| 入口 | 操作 |
| --- | --- |
| 团队 | 选择独立的论文目录，设置主控、工程、研究与写作三个角色的供应商和模型，测试后启动。可选择原生对话或终端。 |
| 对话 | 为单次任务选择项目、Codex / Claude Code / Pi、兼容的 API 或官方订阅，以及原生对话或终端。Codex 和 Claude Code 接第三方 API 的原生聊天使用专用 Orca 配置窗口。 |
| 媒体 | 选择项目、对话客户端、生成 API 和模型 ID。在打开的原生聊天里发指令和参考图。附件支持受所选生成接口限制，成功缓存的成品保存在该项目的 `outputs/media/`。 |
| API | 保存可多角色复用的共享配置。需要独立密钥时，在角色的高级设置中编辑专用配置。 |

面板默认从本仓库根目录加载 ARIS 技能。已有团队沿用绑定的 ARIS 目录，也可用 `SUPERARIS_ARIS_REPO` 显式指定完整的 ARIS 检出目录。项目进度存入各自的 `.aris/`。选择 **使用当前工作区** 后，核对路径再操作。独立配置界面的入口是 `.\superaris\.venv\Scripts\pythonw.exe .\superaris\orca\control.py`。

### 模型和推理强度

在角色或共享 API 设置中选择初始档位。在 Orca 原生对话框下方点击模型名称，可调整当前会话的推理强度。官方订阅使用客户端提供的档位。自定义 API 根据本机模型元数据、已知模型映射和接口能力显示选项。中转对同名模型的实际支持可能不同，未知模型不会强制写入预设强度。

团队工程角色使用 AI Ping 的 Anthropic 协议时，若 Claude Code 的目录没有该模型对应的档位，应用线路时会通过 Pi 打开同一 API 的原生对话。Pi 的工具权限可在角色高级设置里调整。官方 Codex 和 Antigravity 使用各自的登录状态。

### 恢复会话

- 标签页仍在但派单失败时，在 **团队 → 项目工具** 恢复已有会话绑定。若提示接收器停用，可在提示处启用。
- 旧 Pi 会话缺少档位时，先保存草稿，再到 **配置 → 高级设置 → 刷新推理档位**。仅在需要时重连空闲的原会话。
- 需要全新上下文时，点击对应角色旁的重启图标，核对项目后确认。应用新的工程或写作线路也会打开新会话。

### 三角色 Idea 提议

在主控会话中调用 `aris-idea-proposal`。Main 先把需求写入 `notes/<run>/REQUIREMENTS.md`，再冻结共享检索简报。三人独立交稿，讨论后各交融合稿，由 Main 决定何时送审。每份方案由另外两人交叉评审，六份评审齐备后投票。多数票决定选择、修订、补检索或请求人审，Main 可以说明理由行使否决权。获批后由 PI Writer 整理定稿。

[工作流说明](aris-idea-proposal/references/workflow.md)包含需求版本、派单、目标变更和投票接口。状态脚本在项目的 `idea-proposal/<run>/` 目录保存记录并导出 `IDEA_PROPOSAL.md` 和 `DECISIONS.json`。此阶段只交付提案。

### 配置和隐私

API 配置存放在 `%LOCALAPPDATA%\SuperARIS-Orca\api-profiles`，Key 使用 Windows DPAPI 加密。新设备需自行登录订阅、填写 Key。第三方 API 会收到发给该线路的提示和选用的参考材料。请先核对供应商地址。请勿提交本机凭据、会话数据、研究目录、生成文件或虚拟环境。

## 验证

在仓库根目录运行以下命令。Python 测试使用临时项目，面板测试使用模拟宿主。

```powershell
.\superaris\.venv\Scripts\python.exe -m unittest discover -s .\superaris\orca\tests
orca plugin check .\superaris\orca\orca-panel
orca plugin check .\superaris\orca\orca-router
orca plugin test .\superaris\orca\orca-panel
```
