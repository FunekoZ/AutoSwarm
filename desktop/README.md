**原项目 [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [原版 Desk 指南](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.zh-CN.md) · [从源码运行](https://github.com/HKUDS/AutoSwarm/blob/main/desktop/README.zh-CN.md#开始使用)

# AutoSwarm Roster

[English](README.en.md) · [返回首页](../README.md)

## 任务画布

「私人助理」页的「对话」「轨迹」后面是「画布」。它把主会话按开始时间从左到右排开，子任务接在派出它的任务右侧，一眼能看到谁在跑、谁派了谁。

![示例数据中的三个会话：已完成的反馈整理、带断额接续的对比功能，以及合成一组的八个页面检查](../docs/assets/FunekoZ/canvas-zh.png)

- **筛选**：切换全部或进行中的任务，时间范围从 24 小时到 30 天。点时间标尺上的日期，定位到那一天。
- **连线**：区分同平台派发、跨平台派发、断额接续和协作消息。协作消息默认只显示选中任务的。
- **分组**：一个任务派出六个以上没有下级的子任务时，它们合成一张卡，点击展开。
- **移动视图**：滚轮缩放，Shift 加滚轮左右移动，拖空白处、按中键或按住空格拖动平移。
- **调整位置**：拖动卡片，按住 Shift 连同下级一起拖，拖分组标题移动整组。位置保存在本机，「重新排齐」恢复自动排布。
- **查看任务**：单击显示任务说明、最后回复、上下级和协作消息，双击打开会话或任务。
- **键盘**：方向键在卡片间移动，回车选中，`+` `-` 缩放，`0` 看全部，`L` 定位最新，`Esc` 关闭详情。

## 子智能体配置

从左侧栏的「额度与用量」下方打开「子智能体配置」。默认提供主智能体、常规任务、前端文档、机械工作四个角色。你可以按需新增角色。

- **角色与模型**　为子智能体指定角色和模型，可从全部 14 个 CLI 或主智能体所在工具中选择。「启用条件」只写分派门槛和例外，供主智能体选人。「详细职责」只写接手后的步骤、权限和交付要求，选定角色后再读取。
- **先问我**　把需要事先确认的事项交给主智能体。原生权限审批与付费确认仍单独生效。
- **派发预览**　保存规则后，选一个角色查看当前首选、备选和跳过原因。

默认只勾选**主智能体**，唯一候选是「与主智能体相同」。**常规任务**、**前端文档**和**机械工作**都不勾选，候选列表为空。新建角色也从未勾选的空列表开始。升级不会覆盖已保存的配置。

尚未写入 `tools` 的新增工具也能在 Desk 里选进角色并保存。自动派发会将其记为「未配置」并跳过，不会影响原有的手动 `autoswarm run --agent` 调用。

选好平台后，点模型输入框搜索原生目录。用鼠标点选，或用方向键和回车选择。没有目录时可以手填完整型号。除 Antigravity 系列匹配外，强度留空会沿用原生默认值。

- **系列最新版**　在原生型号（如 Codex 或 Antigravity）中查找输入的片段，不区分大小写。比如输入 `neo` 或 `NEO`，选择 `neon` 和强度 `xhigh`，即可匹配 `gemini-4-neon-xhigh`。只填 `gemini` 会同时匹配多个系列。多个版本按型号中的文字和数字排序。
- **指定型号**　11 个新增工具默认采用此方式。可用片段搜索，选中后保存完整型号。手填时请保留原生大小写和提供商前缀。
- **系列别名**　Claude Code 使用它自己提供的[模型别名](https://code.claude.com/docs/en/model-config)。选中别名后，由 Claude Code 解析对应型号。

点「添加候选」后，第一项的优先级为 1。拖动行首手柄可以调整角色或模型的顺序。移动模型时，优先级数字留在原位。

勾选角色并保存后，它才会参与派发。每个启用的角色都需要至少一个候选。取消勾选会保留模型和职责。删除最后一个候选时，Desk 会自动取消勾选该角色。主智能体始终启用，不能移除它的最后一个候选。

在「角色与模型」中点「恢复默认」，再点「保存修改」，会移除自定义角色，并把四个内置角色的勾选状态、候选和职责恢复到初始设置。「先问我」和停派线可以在各自页面单独恢复。

![常规任务默认未勾选、候选模型为空的初始状态](../docs/assets/FunekoZ/roles-zh.png)

## 主智能体交接

在「角色与模型」中选「主智能体」，设置「接近额度停派线时」的处理方式。

- **自行决定**　主智能体根据五小时、每周和每月的剩余额度、停派线和下一阶段的工作量决定是否交接。
- **每次问我**　主智能体先说明进度和拟接手的模型，得到同意后才转移。已有配置默认使用此项。
- **不转移**　主智能体留在当前会话。子任务断额后仍可自动接续。

![主智能体交接设置与默认「与主智能体相同」候选](../docs/assets/FunekoZ/lead-transfer-zh.png)

主智能体默认只选同端。如需交接，请至少添加一个使用其他额度池的候选模型。交接沿用候选顺序和「没有可用候选时」设置，跳过已交出的额度池及同一 `quota_group` 下的其他工具。新会话收到任务简报和剩余工作，原会话保留，负责收取结果和处理审批。

主智能体在开始长任务、进入下一阶段或接回断额任务时用 `autoswarm lead-transfer` 检查额度和候选。如果当前宿主无法自动识别额度池（或需区分 Antigravity 的 `gemini` 与 `3p` 池），可加 `--from-pool POOL`，支持全部 15 个池名（`codex`、`gemini`、`3p`、`claude` 及 11 个新增工具键）。这个命令只预览。确认需要交接后，用 `autoswarm lead-transfer --input BRIEF.md` 提交包含目标、进度和限制的简报。「每次问我」模式只在用户同意本次交接后附加 `--confirmed CHOICE`。`CHOICE` 使用预览返回的 `confirmation_choice`，接手模型变更后需重新确认。

## 额度与用量

打开左侧栏的「额度与用量」，查看各订阅的剩余额度、重置时间和本周期平均消耗速度。Antigravity 的 Gemini、Claude 分开显示，Claude Code 单独列出，当活跃额度池返回月度额度时，表格会自动显示「每月」列。未安装的 CLI 以及已安装但未配置且无本机用量的平台合并列在页面底部的「未安装或未配置的平台」里，并附带读数和用量来源说明。近七天的 Token 用量来自本机日志，仅作参考，不据此推算套餐余额。

各平台分开查询，先返回的先更新，不用等最慢的平台。还在查询的平台会标明「正在查询…」，并先显示上次的读数和时间。查询失败时保留上次读数，标为「读数过期」。

![使用示例数据展示订阅额度和近七天本机用量](../docs/assets/FunekoZ/quota-zh.png)

点右上角的「额度停派线」，分别设置各周期的最低剩余额度。Codex、Antigravity（Gemini / Claude）与 Claude Code 使用 `stop_5h` 和 `stop_weekly`，11 个新增工具额外提供 `stop_monthly`。各停派线默认均为 **1%**，**剩余 0% 始终停派**（即使停派线设为 `0`）。任一已知周期低于设定值，就暂停向对应额度池自动派发。月度余额不计入周额度富余排序。保存只更新停派线。

![各额度池的五小时、每周和每月停派线](../docs/assets/FunekoZ/limits-zh.png)

### 近七天本机用量来源

用量统计只读本机日志和 SQLite 数据库。超出扫描上限或记录不完整时标记「部分记录」。横线表示没有可靠读数。余额由独立的订阅查询提供。

| 平台（`tools` 键） | 本机来源 | 说明与限制 |
| --- | --- | --- |
| Codex（`codex`） | 会话记录（`$CODEX_HOME/sessions`、`archived_sessions`） | 标准本机日志 |
| Antigravity（`agy`） | 对话轨迹（`$GEMINI_HOME/antigravity*/brain`） | 标准本机日志 |
| Claude Code（`claude`） | 项目日志（`$CLAUDE_CONFIG_DIR/projects`） | 标准本机日志 |
| OpenCode（`opencode`） | `opencode.db` 与旧版 `storage/message` JSON（`$XDG_DATA_HOME/opencode`） | 兼容 v1 / v2 格式 |
| Cursor（`cursor`） | 无 | 无可靠原生本机 Token 记录，显示「无可靠来源」 |
| Copilot CLI（`copilot`） | 会话 `events.jsonl`（`$COPILOT_HOME/session-state`） | 读取 `session.usage_record` |
| Muse（`muse`） | Muse 会话数据目录下的 `session.jsonl` | 包含子智能体日志 |
| CodeBuddy（`codebuddy`） | 项目 `.jsonl` 日志（`$CODEBUDDY_CONFIG_DIR/projects`） | 包含子智能体日志 |
| Hermes（`hermes`） | `logs/agent.log*`（`$HERMES_HOME`） | **部分记录**，仅解析日志里的 API 调用行 |
| Nanobot（`nanobot`） | 原生配置同目录的 `llm_usage.sqlite3`（默认 `~/.nanobot`） | 排除估算值，含估算行时标为部分记录 |
| DeepSeek Harness（`dsh`） | `session*.jsonl` / `.zstd`（`$DSH_HOME/sessions`） | 读取 `.zstd` 压缩日志需要 Python 3.14（[`compression.zstd`](https://docs.python.org/3.14/library/compression.zstd.html)） |
| Grok Build（`grok`） | `updates.jsonl`（`$GROK_HOME/sessions`） | 仅统计 `turn_completed` 用量，不计上下文占用 |
| Kimi Code（`kimi`） | `wire.jsonl`（`$KIMI_CODE_HOME/sessions` 与旧版 `$KIMI_SHARE_DIR`） | 自动对步骤和用量事件去重 |
| JiuwenSwarm（`jiuwen`） | `history.jsonl`（`$JIUWENSWARM_DATA_DIR/agent/sessions`） | 读取 `chat.usage_summary` |

## 子任务接续记录

子任务列表把原任务和接手方放在同一行。展开可以看断额原因、计划和文件路径，也可以跳回原任务。查看记录不会启动接续。演示空间的「落地页改版 A/B」包含[接续示例](../docs/assets/FunekoZ/handoff-zh.png)。

接手方必须能保留原任务的权限限制。工具必须为当前请求返回明确的断额信号。HTTP 429、重试、取消和报错文字都不会单独触发接续。下表的 ACP 断额指当前请求返回 `-32003`，且工具已声明额度能力或同时返回额度池、计量项等可核实字段。不同版本未必会发出该信号。

## 安装 CLI

在「额度与用量」页面点顶部工具栏的「安装 CLI」，或向下滚动到页面底部的「未安装或未配置的平台」一节。该列表合并展示未安装的 CLI，以及已安装但未配置且无本机用量的平台。

未安装的 CLI 原样列出在本机运行的官方命令，并附官方说明链接。点「安装」后逐个执行，其余排队；排队中或正在安装时可以取消。安装完成后 Desk 会重新检测。已安装但未配置的平台仅列出版本与状态，不参与自动派发。

![额度与用量页面中的「未安装或未配置的平台」列表，使用示例数据展示未安装、正在安装、安装完成和已安装未配置状态](../docs/assets/FunekoZ/install-zh.png)

- **Node.js**　CodeBuddy（Node.js 18+）、DeepSeek Harness（Node.js 24+）以及 Windows 上的 OpenCode 通过 `npm` 安装。缺少对应版本的 Node.js 时，页面会禁用安装并给出下载链接。
- **uv**　Nanobot 和 JiuwenSwarm 通过 `uv` 安装。缺少 `uv` 时，命令会先运行 `uv` 的官方安装命令，再安装对应 CLI。
- **WinGet**　Windows 上的 Copilot CLI 优先用 WinGet，本机没有 WinGet 时改用 `npm`（需要 Node.js 22+）。
- **Git for Windows**　Kimi Code 在 Windows 上首次启动前需要 Git for Windows。

装好后需要自己在终端登录或完成首次配置，页面会在对应行给出运行命令（如 `claude`、`hermes setup`）。

安装不会自动把 CLI 加进派发配置。需要参与自动派发时，先在[接入自己的订阅](#接入自己的订阅)里启用，再在「子智能体配置」里选用。Desk 不负责更新和卸载。

## 接入自己的订阅

[示例配置](../docs/examples/dispatch.json)默认关闭外部工具，主智能体仅保留「与主智能体相同」，其余内置角色默认未勾选且候选模型为空。

1. 将示例复制到仓库外。在 `tools` 中按[下表](#平台支持一览)配置已安装的工具。例如，已核实使用订阅的 Muse 可写成 `"muse": {"enabled": true, "billing": "plan"}`。
   - **确认使用订阅且已关闭按量付费回退**后再选 `plan`。按量付费选 `metered`。
   - 仅打算继续手动用 `autoswarm run --agent` 调用的新增工具，可不写入 `tools`，不会被派发规则拦截。
2. 在 `roles[].models` 中添加完整型号、系列或别名，并将要启用的角色设为 `"enabled": true`。也可以先导入，随后在 Desk 中添加候选、勾选角色并保存。
   - 多个工具共用同一订阅时，给它们的 `tools.<key>.quota_group` 填相同的非空字符串。接续和主控交接会一起跳过这些工具。读数和付费授权仍分别核实。Antigravity 的两个池独立管理，不支持该字段。
3. 用 `autoswarm config --import-dispatch PATH` 导入，确保 CLI、Skill 和 Desk 指向同一个 `AUTOSWARM_HOME`。重复导入会更新已有规则，请先合并本地修改。
   - 已纳入 `tools` 的按量账号或额度未知账号，经用户明确同意后，可在 `autoswarm run --agent` 或 `autoswarm handoff --agent` 指定 `--model` 时附加 `--allow-metered` 或 `--allow-unknown`，两者都不能突破已知停派线。

在本分支的 `desktop` 目录执行 `npm start -- --quota` 可直接进入额度页。设置环境变量 `AUTOSWARM_DESK_MANAGE_SKILLS=0` 可关闭 Desk 的 Skill 自动安装和更新。

### 平台支持一览

| 平台（`tools` 键） | 额度池 | 订阅额度读数 | 模型目录与强度 | 原生断额信号 |
| --- | --- | --- | --- | --- |
| Codex（`codex`） | `codex` | 原生 `app-server`（5 小时、每周） | 原生 `model/list`，系列或完整型号 + 强度 | `usageLimitExceeded` |
| Antigravity（`agy`） | `gemini`、`3p` | 原生 `agy usage --json`（5 小时、每周） | `agy models`，系列 + 强度，或完整型号（含强度） | 结构化断额错误 |
| Claude Code（`claude`） | `claude` | `statusLine` JSON / `AUTOSWARM_CLAUDE_QUOTA_FILE` | 原生[模型别名](https://code.claude.com/docs/en/model-config) + 强度 | `rate_limit_event` + 错误 |
| OpenCode（`opencode`） | `opencode` | `opencode-go/` 配 `AUTOSWARM_OPENCODE_GO_KEY`，或额度文件 | v1 `opencode models`，v2 ACP，按型号校验变体 | 结构化断额（v1 JSON / v2 ACP `provider.quota`） |
| Cursor（`cursor`） | `cursor` | 原生宣告 ACP `quota/status` 时，或额度文件 | `--list-models`，完整型号已含强度 | ACP 断额 |
| Copilot CLI（`copilot`） | `copilot` | 原生 `account.getQuota`（有限 `premium_interactions`），或额度文件 | ACP / CLI 参数，支持时传 `--reasoning-effort` | ACP 断额 |
| Muse（`muse`） | `muse` | 原生 MSP `usage/read`（近 10 分钟），或额度文件 | 新版 MSP `model/list` 或手填完整型号，按型号选强度 | 终态 MSP `modelError` 含 `quota` 字段 |
| CodeBuddy（`codebuddy`） | `codebuddy` | 原生宣告 ACP `quota/status` 时，或额度文件 | ACP 目录，按型号选强度 | ACP 断额 |
| Hermes（`hermes`） | `hermes` | 原生 `hermes usage --json`（仅默认型号），或额度文件 | ACP 目录，协议提供时可选强度 | 结构化 `billing` / `usage_window` 或 ACP 断额信号 |
| Nanobot（`nanobot`） | `nanobot` | 仅额度文件（无通用原生接口） | 原生 SDK / ACP 目录，按预设选强度 | 目前无法区分断额与账单错误 |
| DeepSeek Harness（`dsh`） | `dsh` | 原生宣告 ACP `quota/status` 时，或额度文件 | ACP `provider/model` 路由，协议提供时可选强度 | ACP 断额 |
| Grok Build（`grok`） | `grok` | 原生宣告 ACP `quota/status` 时，或额度文件 | ACP 目录 / `--model`，`--reasoning-effort` | 机器码 `subscription:free-usage-exhausted` 或 ACP 断额 |
| Kimi Code（`kimi`） | `kimi` | 原生本地 `web --no-open` KAP（仅托管型号），或额度文件 | ACP 模型别名，`thinking` 强度控制 | ACP 断额 |
| JiuwenSwarm（`jiuwen`） | `jiuwen` | 仅额度文件（无通用原生接口） | 原生 `model.list`，无强度选项 | 当前请求的 `quota_exhausted` |

### Claude Code 额度读数

如果使用 Claude Code 订阅，让自己的 [statusLine 脚本](https://code.claude.com/docs/en/statusline)把输入中的 `rate_limits` 对象另存为 JSON，保留 `rate_limits` 这个顶层字段。只需保存 `five_hour` 和 `seven_day` 下的 `used_percentage`、`resets_at`，无需保存会话内容。AutoSwarm 不会替你修改 Claude Code 设置。

默认读取 Claude Code 配置目录（`CLAUDE_CONFIG_DIR` 或 `~/.claude`）下的 `autoswarm-statusline.json`。已有读数文件可以直接把 `AUTOSWARM_CLAUDE_QUOTA_FILE` 设为它的绝对路径。此时只读取指定文件。请给 Desk 和 CLI 设置相同的路径。文件缺失、超过十分钟未更新或没有有效窗口时，不会自动派给该账号。

### 各平台原生读数条件

新增工具按默认账号查询。设置了 `providers.<tool>.args` 或在启动命令中加了选项时，系统无法确认账号一致，会跳过原生查询。遇到这种情况，可以配置下方的额度文件。

- **OpenCode Go** 需要显式设置 `AUTOSWARM_OPENCODE_GO_KEY`，使用与 CLI 相同的订阅密钥。只向[官方用量接口](https://opencode.ai/docs/console/go)查询。读数只适用于 `opencode-go/` 型号。
- **Copilot** 要求新版 [`account.getQuota`](https://github.com/microsoft/copilot-sdk/blob/v2.0.17-preview.26/nodejs/src/generated/rpc.ts) 支持强制刷新，且 `premium_interactions` 有明确上限和重置时间。仅返回旧 `quotaSnapshots` 的版本、估算的月重置和自定义提供商均不适用。
- **Kimi Code** 通过临时的本地 [KAP 服务](https://github.com/MoonshotAI/kimi-code/blob/fb9d7e33f5c6e99e42efe91226c3baefe047495a/packages/kap-server/src/routes/oauth.ts) 查询托管型号，使用 `kimi web --no-open`，仅监听 `127.0.0.1`。遇到[滚动窗口误报零消耗](https://github.com/MoonshotAI/kimi-code/issues/3908)等无法核实的读数会跳过。
- **Hermes** 使用 [`hermes usage --json`](https://github.com/NousResearch/hermes-agent/blob/main/hermes_cli/subcommands/usage.py) 返回的默认账号窗口。派发前还要核对当前默认型号。
- **Muse** 查询 [MSP `usage/read`](https://github.com/meta-models/muse-code-sdk/blob/main/schema/msp/msp.d.ts)，只采纳十分钟内的观测。
- **Cursor、Grok Build、CodeBuddy 和 dsh** 只有在已安装版本声明支持 [ACP `quota/status` 草案](https://github.com/agentclientprotocol/agent-client-protocol/blob/main/docs/protocol/v1/draft/quotas.mdx) 并报告单一明确的订阅池时才能读取。当前版本可能没有这个接口。

### 显式额度文件

11 个新增工具均支持通过环境变量 `AUTOSWARM_<大写键>_QUOTA_FILE` 指定只读本地 JSON 文件（如 `AUTOSWARM_CURSOR_QUOTA_FILE`、`AUTOSWARM_OPENCODE_QUOTA_FILE`、`AUTOSWARM_DSH_QUOTA_FILE`）。Claude Code 仍沿用 `AUTOSWARM_CLAUDE_QUOTA_FILE` 及上节 `statusLine` 格式。

- **优先级**　未设置环境变量时优先使用原生读数，一旦指定该变量（请为 Desk 和 CLI 设置相同的绝对路径），AutoSwarm **只读取该文件**，不会静默回退到原生接口。
- **可信来源与校验**　请使用可信来源同步的真实订阅数据，不要用本机 Token 数推算。文件缺失、非绝对路径、超过 64 KB、`observed_at` 缺失/在未来/超过 10 分钟、任一窗口 `resets_at` 已过期、包含未知周期键，或 `tool` 与 `models` 和实际派发型号不匹配时，一律拒绝或跳过。
- **字段说明**　`observed_at` 与 `resets_at` 支持 Unix 秒或带时区的 ISO-8601 时间，`windows` 只填实际已知的周期（`five_hour`、`weekly`、`monthly`），`used_percentage` 为**已用百分比**（`0`–`100`）。

示例中的时间已过期，直接复制不会让工具获得自动派发资格。

```json
{
  "tool": "cursor",
  "models": ["example-model-high"],
  "observed_at": "2025-01-01T00:00:00Z",
  "windows": {
    "five_hour": {
      "used_percentage": 25,
      "resets_at": "2025-01-01T05:00:00Z"
    },
    "weekly": {
      "used_percentage": 40,
      "resets_at": "2025-01-08T00:00:00Z"
    }
  }
}
```
