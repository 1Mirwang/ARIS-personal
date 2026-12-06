---
name: aris-idea-proposal
description: Coordinate a SuperARIS team to propose a research idea using one shared search brief, independent drafts, cross-review, majority voting, and a PI Writer handoff. Use for “Idea 提议”, “三角色评审投票”, or proposal-only research ideation before experiments or formal citations.
---

# ARIS Idea 提议

本阶段交付一份通过评审的 Idea 方案说明，以及相应的提案版本、票数和决策记录。检索用于澄清问题和判断方向。工作包和定稿以可检验的假设和待核实点表述结论。阶段范围到 Idea 说明为止，实验、实验计划、正式引用和论文写作由后续独立任务启动。

## 开始或恢复

进行中若出现可能改变研究目标、且现有授权无法回答的问题，Main 发起[目标变更表决](references/workflow.md#目标变更表决)。三个角色独立表决是否请求用户裁决，Main 可在三票收齐后说明理由并一票否决多数意见。变更目标须取得用户明确授权。

1. 从项目的 SuperARIS 绑定确认 `main`、`engineer`、`writer` 与各自的写入范围。Main 负责协调和记录。已有运行先用 `scripts/idea_round.py ... status` 恢复；新运行先整理任务目标、约束、授权范围以及用户资料。
2. 由 Main 整理一份共享资料包。可纳入任务授权范围内的检索摘要、事实、矛盾点和待核实点。用 `init` 冻结资料。对所有角色发同一版材料，默认两轮审查、最多三轮。每次进入需要同事产物的阶段，Main 给对应角色的原会话主动派发工作包并核对投递结果。Orca 的投递和查重步骤见操作说明。
3. 三个角色各自交一份独立提案。Main 先记录自己的初稿，再读取其他提案。所有提案入档后才公开，按 `A`、`B`、`C` 编号。每份提案由其他两人分别评审；评审完成前各评审人独立写意见。原作者不审自己的提案。
4. 组织讨论和修订，每轮由三人独立投票。至少两票选同一方案、补检索、请求人类评审或继续修订，按该多数推进。先记录 Main 的票再收看其余票。若缺少判断方向的证据或可借鉴的机制，投补检索票并写明问题。进入 `search` 后，由 Main 按[补检索与方案修订](references/workflow.md#补检索与方案修订)选读目标方向 3 篇、交叉方向约 5 篇近期论文，保存原文到项目 `refs/`，将逐篇分析与修订建议作为同一份增量资料同步给三人。无多数按记录进入复投或人审，见流程接口说明。人审状态保留原记录，等用户实际回复后再恢复。
5. 对通过的方案，Main 有记录理由的一票否决权。否决后退回修订或提请人类裁决。通过后由 `writer` 兼任 PI Writer，按已通过的提案版本整理 `IDEA_PROPOSAL.md`。如果定稿想改变核心机制、主张或适用范围，提交重审或交人裁决。阶段到方案定稿结束。

读 [操作与交付格式](references/workflow.md) 执行。优先复用原 SuperARIS 角色会话和现有项目记录，用 `watch` / `report` 跟踪产物。把阶段幂等检查、计票、状态变更交给脚本；它只读写当前项目，不调模型或网络。调用此技能本身不启动新工作台或新代理。缺失角色暂停并列出待补角色；只有在用户允许时才使用明确指定的独立评审来源。不同 API 的独立性按实际模型家族和上下文判断。
