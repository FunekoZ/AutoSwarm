**原项目 [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [原版 Desk 指南](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.zh-CN.md) · [从源码运行](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.zh-CN.md#开始使用)

# AutoSwarm · FunekoZ

[English](README.md) · [返回分支首页](../README.zh-CN.md)

## 子智能体配置

从左侧栏的「额度与用量」下方打开「子智能体配置」。默认提供主智能体、常规任务、前端文档、机械工作四个角色。你可以按需新增角色。

- **角色与模型**　为子智能体指定角色和模型。「启用条件」只写分派门槛和例外，供主智能体选人。「详细职责」只写接手后的步骤、权限和交付要求，选定角色后再读取。
- **先问我**　把需要事先确认的事项交给主智能体。原生权限审批与付费确认仍单独生效。
- **派发预览**　保存规则后，选一个角色查看当前首选、备选和跳过原因。

内置子角色和新增角色默认依次使用 Codex 的 `astra`、`sol` 和 Antigravity 的 `neon`，强度均为 `xhigh`。发布新版不会重写已保存的角色。Astra 和 Sol 共用 Codex 额度，Codex 断额后会跳过这两个候选。

选好平台后，点模型输入框就能搜索工具返回的候选。可以直接点选，也可以用方向键和回车。未读到列表时仍能手动填写。

- **系列最新版**　在 Codex 或 Antigravity 的型号中查找输入的片段，不区分大小写。比如输入 `neo` 或 `NEO`，选择 `neon` 和强度 `xhigh`，即可匹配 `gemini-4-neon-xhigh`。只填 `gemini` 会同时匹配多个系列。多个版本按型号中的文字和数字排序。
- **指定型号**　可以用片段搜索，选中后会保存完整型号。派发时匹配完整型号，忽略大小写。Antigravity 的完整型号已包含强度时，无需再选强度。
- **系列别名**　Claude Code 使用它自己提供的[模型别名](https://code.claude.com/docs/en/model-config)。选中别名后，由 Claude Code 解析对应型号。

你可以增删角色和候选模型，拖动行首的手柄调整顺序。移动模型时，优先级数字留在原位。比如把 Gemini 拖到优先级 1 的位置，它就会优先参与派发。每个角色至少保留一个候选模型。

取消勾选即可暂停使用某个角色，保留它的模型和职责。主智能体始终启用。点「恢复默认」可以撤销自定义配置，点「保存修改」后才生效。在「角色与模型」页恢复默认会回到上述四个角色，移除其他角色，重置模型和职责。「先问我」和额度停派线可以在各自页面单独恢复。

![常规任务默认按 Astra、Sol、Neon 排序，可从候选框选择 Gemini 系列](../docs/assets/personal/roles-zh.png)

## 主智能体交接

在「角色与模型」中选「主智能体」，设置「接近额度停派线时」的处理方式。

- **自行决定**　主智能体根据五小时和每周的剩余额度、停派线和下一阶段的工作量决定是否交接。
- **每次问我**　主智能体先说明进度和拟接手的模型，得到同意后才转移。已有配置默认使用此项。
- **不转移**　主智能体留在当前会话。子任务断额后仍可自动接续。

![主智能体交接方式和候选模型示例](../docs/assets/personal/lead-transfer-zh.png)

交接沿用主智能体的候选顺序和「没有可用候选时」设置。请至少配置一个使用其他额度池的模型。同一任务不会转回已交出的额度池。新会话收到任务简报和剩余工作，原会话保留，负责收取结果和处理审批。

主智能体在开始长任务、进入下一阶段或接回断额任务时用 `autoswarm lead-transfer` 检查额度和候选。这个命令只预览。确认需要交接后，用 `autoswarm lead-transfer --input BRIEF.md` 提交包含目标、进度和限制的简报。「每次问我」模式只在用户同意本次交接后附加 `--confirmed CHOICE`。`CHOICE` 使用预览返回的 `confirmation_choice`，接手模型变更后需重新确认。

## 额度与用量

打开左侧栏的「额度与用量」，查看各订阅的剩余额度、重置时间和本周期平均消耗速度。Antigravity 的 Gemini、Claude 分开显示，Claude Code 单独列出。近七天的 Token 用量来自本机日志，读取不全时标记「部分记录」，不据此推算套餐余额。

![使用示例数据展示订阅额度和近七天本机用量](../docs/assets/personal/quota-zh.png)

点右上角的「额度停派线」，分别设置五小时和每周的最低剩余额度。任一周期低于设定值，就暂停向对应额度池自动派发。保存只更新停派线。

![各额度池的五小时和每周停派线](../docs/assets/personal/limits-zh.png)

## 子任务接续记录

子任务列表把原任务和接手方放在同一行。展开可以看断额原因、计划和文件路径，也可以跳回原任务。查看记录不会启动接续。演示空间的「落地页改版 A/B」包含[接续示例](../docs/assets/personal/handoff-zh.png)。

## 接入自己的订阅

[示例配置](../docs/examples/dispatch.json)默认关闭外部工具。启用之前，预览会列出跳过候选的原因，任务由主智能体处理。

1. 将示例配置复制到仓库外。按实际安装情况启用 `tools` 下的 `codex`、`agy` 或 `claude`，将对应的 `enabled` 设为 `true`。确认使用订阅后才将 `billing` 设为 `"plan"`。Claude Code 还需要[设置额度读数](#claude-code-额度读数)。
2. 将 `roles[].models` 改成对应 CLI 可用的型号或系列。要自动接续，需为同一角色配置另一位有可用额度、能保留权限的外部候选。
3. 用 `autoswarm config --import-dispatch PATH` 导入，确保 CLI、Skill 和 Desk 指向同一个 `AUTOSWARM_HOME`。重复导入会更新已有规则，请先合并本地修改。

在本分支的 `desktop` 目录执行 `npm start -- --quota` 可直接进入额度页。设置环境变量 `AUTOSWARM_DESK_MANAGE_SKILLS=0` 可关闭 Desk 的 Skill 自动安装和更新。

### Claude Code 额度读数

如果使用 Claude Code 订阅，让自己的 [statusLine 脚本](https://code.claude.com/docs/en/statusline)把输入中的 `rate_limits` 对象另存为 JSON，保留 `rate_limits` 这个顶层字段。只需保存 `five_hour` 和 `seven_day` 下的 `used_percentage`、`resets_at`，无需保存会话内容。AutoSwarm 不会替你修改 Claude Code 设置。

默认读取 Claude Code 配置目录（`CLAUDE_CONFIG_DIR` 或 `~/.claude`）下的 `autoswarm-statusline.json`。已有读数文件可以直接把 `AUTOSWARM_CLAUDE_QUOTA_FILE` 设为它的绝对路径。此时只读取指定文件。请给 Desk 和 CLI 设置相同的路径。文件缺失、超过十分钟未更新或没有有效窗口时，不会自动派给该账号。
