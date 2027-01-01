**原项目 [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [原版 Desk 指南](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.zh-CN.md) · [从源码运行](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.zh-CN.md#开始使用)

# AutoSwarm · FunekoZ

[English](README.md) · [返回分支首页](../README.zh-CN.md)

## 子智能体配置

从左侧栏的「额度与用量」下方打开「子智能体配置」。

- **角色与模型**　为子智能体指定角色和模型。在「启用条件」里写哪些任务交给它，在「详细职责」里写它接手后该怎么做。
- **先问我**　把需要事先确认的事项交给主智能体。原生权限审批与付费确认仍单独生效。
- **派发预览**　保存规则后，选一个角色查看当前首选、备选和跳过原因。

在「匹配方式」里选「系列最新版」，填写模型系列，AutoSwarm 会从工具列出的型号中选出符合条件的最新版本。比如在 Antigravity 填 `gemini`、强度选 `high`，就会匹配该强度下最新的 Gemini。要固定版本，选「指定型号」并填完整型号。Claude Code 自行解析[模型别名](https://code.claude.com/docs/en/model-config)，例如 `opus`。

你可以增删角色和候选模型，拖动行首的手柄调整顺序。移动模型时，优先级数字留在原位。比如把 Gemini 拖到优先级 1 的位置，它就会优先参与派发。每个角色至少保留一个候选模型。

取消勾选即可暂停使用某个角色，保留它的模型和职责。主智能体始终启用。点「恢复默认」可以撤销自定义配置，点「保存修改」后才生效。在「角色与模型」页恢复默认会移除新增角色，重置内置角色、模型和职责。「先问我」和额度停派线可以在各自页面单独恢复。

![「界面与文稿」角色优先用 Gemini，备选为主智能体所在的工具](../docs/assets/personal/roles-zh.png)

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

[示例配置](../docs/examples/dispatch.json)默认关闭外部工具。导入后，常规任务的预览会选中同端候选，由主智能体用当前工具安排执行。

1. 将示例配置复制到仓库外。按实际安装情况启用 `tools` 下的 `codex`、`agy` 或 `claude`，将对应的 `enabled` 设为 `true`。确认使用订阅后才将 `billing` 设为 `"plan"`。Claude Code 还需要[设置额度读数](#claude-code-额度读数)。
2. 将 `roles[].models` 改成对应 CLI 可用的型号或系列。要自动接续，需为同一角色配置另一位有可用额度、能保留权限的外部候选。
3. 用 `autoswarm config --import-dispatch PATH` 导入，确保 CLI、Skill 和 Desk 指向同一个 `AUTOSWARM_HOME`。重复导入会更新已有规则，请先合并本地修改。

在本分支的 `desktop` 目录执行 `npm start -- --quota` 可直接进入额度页。设置环境变量 `AUTOSWARM_DESK_MANAGE_SKILLS=0` 可关闭 Desk 的 Skill 自动安装和更新。

### Claude Code 额度读数

如果使用 Claude Code 订阅，让自己的 [statusLine 脚本](https://code.claude.com/docs/en/statusline)把输入中的 `rate_limits` 对象另存为 JSON，保留 `rate_limits` 这个顶层字段。只需保存 `five_hour` 和 `seven_day` 下的 `used_percentage`、`resets_at`，无需保存会话内容。AutoSwarm 不会替你修改 Claude Code 设置。

默认读取 Claude Code 配置目录（`CLAUDE_CONFIG_DIR` 或 `~/.claude`）下的 `autoswarm-statusline.json`。已有读数文件可以直接把 `AUTOSWARM_CLAUDE_QUOTA_FILE` 设为它的绝对路径。此时只读取指定文件。请给 Desk 和 CLI 设置相同的路径。文件缺失、超过十分钟未更新或没有有效窗口时，不会自动派给该账号。
