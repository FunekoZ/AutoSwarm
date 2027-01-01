<div align="center">

<h1><a href="https://github.com/HKUDS/AutoSwarm"><img src="docs/assets/autoswarm/AutoSwarm-logo.png" width="44" height="44" align="absmiddle" alt=""> HKUDS/AutoSwarm</a></h1>

**[AutoSwarm 原项目](https://github.com/HKUDS/AutoSwarm)** · [官方发行版](https://github.com/HKUDS/AutoSwarm/releases) · [原论文](https://arxiv.org/abs/2610.33048)

原项目由 [Zhonghang Li](https://github.com/LZH-YS1998) 和 [Zongwei Li](https://github.com/Zongwei9888) 维护。感谢 HKUDS 团队和贡献者提供多智能体协作、通信、审批与桌面工作区。

</div>

## AutoSwarm · FunekoZ

这是一个非官方社区分支，沿用原版的 CLI、Skill 和 Desk。主智能体可以按角色和订阅额度选人，任务断额后还能从断点继续。

[English](README.md) · [快速开始](#快速开始) · [桌面端](#桌面端) · [八份角色职责](src/autoswarm/assets/references/roles.md)

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3674A7?logo=python&logoColor=white)](pyproject.toml)
[![Desk from source](https://img.shields.io/badge/Desk-Build_from_source-4176E6?logo=electron&logoColor=white)](desktop/README.zh-CN.md)
[![MIT License](https://img.shields.io/badge/License-MIT-238636)](LICENSE)

Codex 已经检查完导航和按钮，也改了 `landing.css`。这时订阅额度耗尽，**剩下的窄屏表单谁来检查？**

如果还有符合条件的候选，系统会把原任务和断点交给新会话。接手方在原工作目录先核对文件，再继续剩余步骤。打开 Desk 里的同一条子任务，就能查看两次调用和交接记录。

<p align="center"><img src="docs/assets/personal/handoff-zh.png" width="850" alt="Desk 示例中，Codex 将移动端布局检查交给 Antigravity，展开后可查看已完成和待处理步骤"></p>
<p align="center"><sub>Desk 演示任务 · 自动接续需要有权限匹配、额度可用的接手方。</sub></p>

官方安装包提供原版 Desk。要试用本分支，请按下方步骤从源码安装。

## ✨ 派发与接续

| 场景 | 本分支的处理方式 |
| --- | --- |
| 每次派活都要挑模型 | 给角色排好候选和优先级。派发前可以预览谁会接手、其他人为什么被跳过。 |
| 希望分工明确，又不想每次塞进八份提示词 | 主智能体先读八条启用条件。选定角色后再读对应细则，执行者只接收自己的职责和任务所需信息。 |
| 同时使用多个订阅 | 五小时和每周额度分别设停派线。同级外派优先使用周额度更富余的候选，按量计费的账号不会自动入选。 |
| 子任务做到一半断额 | 确认额度耗尽后，符合条件的任务最多自动改派一次。指令有变化或无法保留权限时，保留断点供主控核对。 |

## 快速开始

准备 Git 和 Python 3.10 以上版本，在新目录中运行以下命令。[示例配置](docs/examples/dispatch.json)默认关闭外部工具，**第一次选人预览无需登录模型平台，也不会发出任务**。

```sh
git clone --branch personal --single-branch https://github.com/FunekoZ/AutoSwarm.git
cd AutoSwarm
```

**Windows · PowerShell**

```powershell
python -m venv .venv
$env:AUTOSWARM_HOME = "$HOME/.autoswarm-personal"
.\.venv\Scripts\python.exe -m pip install .
.\.venv\Scripts\python.exe -m autoswarm config --import-dispatch docs/examples/dispatch.json
.\.venv\Scripts\python.exe -m autoswarm preview --role ordinary
```

**macOS / Linux · 终端**

```sh
python3 -m venv .venv
export AUTOSWARM_HOME="$HOME/.autoswarm-personal"
.venv/bin/python -m pip install .
.venv/bin/python -m autoswarm config --import-dispatch docs/examples/dispatch.json
.venv/bin/python -m autoswarm preview --role ordinary
```

预览里应该能看到 `"decision": "lead"` 和 `"fallback": false`，Codex 标为 `disabled`。这表示示例优先选择了可用的同端候选。实际运行时，同端选择会返回职责，由主智能体使用当前工具的原生能力安排执行。

Desk、CLI 和 Skill 应指向同一份 `AUTOSWARM_HOME`。新开终端时请重新设置这个环境变量。**重复导入会更新派发规则**，保留已有修改时请先合并配置。后文的 `autoswarm` 命令可在激活虚拟环境后使用，也可替换成上面的 Python 模块调用。

<a id="个人版-desk"></a>

## 桌面端

在同一个终端、仓库根目录下操作。桌面端需要 Node.js 22.12.0 以上版本。以下启动方式关闭了 Skill 的自动安装和更新。

```powershell
# PowerShell
$env:AUTOSWARM_DESK_MANAGE_SKILLS = "0"
$env:AUTOSWARM_DESK_PYTHON = (Resolve-Path .\.venv\Scripts\python.exe).Path
cd desktop
npm ci
npm start -- --quota
```

<details>
<summary>macOS 启动命令</summary>

```sh
export AUTOSWARM_DESK_MANAGE_SKILLS=0
export AUTOSWARM_DESK_PYTHON="$PWD/.venv/bin/python"
cd desktop
npm ci
npm start -- --quota
```

</details>

### 看清哪份订阅还有余量

左侧「额度与用量」显示各平台的余额、重置时间和本周期平均消耗速度。Antigravity 的 Gemini 和第三方模型分开计算。近七天的 Token 用量来自本机日志，读取不全时会标明「部分记录」并隐藏日均值。套餐余额只取平台读数。

<p align="center"><img src="docs/assets/personal/quota-zh.png" width="820" alt="Desk 分别展示五小时和每周套餐余额，以及近七天本机 Token 统计"></p>
<p align="center"><sub>截图使用示例额度和用量数据。</sub></p>

### 设置不同角色的选人规则

在「设置 → 自动派发」里修改角色启用条件、候选模型、优先级、推理强度和无人可派时的处理方式。「先问我」会发给主智能体，原生权限审批和计费确认仍各自生效。

<p align="center"><img src="docs/assets/personal/roles-zh.png" width="850" alt="普通任务的选人规则，Codex 排第一，同端排第二，顶部可以切换派发预览"></p>

[八份独立职责](src/autoswarm/assets/references/roles.md)包含主智能体、规划者、副手、秘书、前端和文字、难任务、普通任务和机械活。例如，关键反例可能改变判断时，副手先独立判断再与主智能体互审。多人交接、依赖和决策需要持续跟进时，秘书负责协调和记录。

修改「启用条件」会更新主智能体看到的选角说明。修改「详细职责」只覆盖对应角色的正文。主智能体模板中的 `<!-- role-selection -->` 会自动展开成最新的选角说明。秘书的同端优先和整组派发偏好单独保存在 JSON 中。

## 从预览到实际派发

1. 把[示例配置](docs/examples/dispatch.json)复制到仓库外。找到已安装的工具，将对应的 `tools.<工具>.enabled` 设为 `true`。`codex`、`agy`、`claude` 分别对应 Codex、Antigravity、Claude Code。**确认使用订阅后**才把 `billing` 设为 `"plan"`。Claude Code 还需要有效的 statusLine 读数。
2. 把示例的 `roles[].models` 改成 CLI 实际提供的型号或系列。要让任务断额后能自动接续，需要为同一角色再配一个能保留原权限的外部候选。只启用可以接收任务内容和断点的工具。
3. 用 `autoswarm config --import-dispatch 配置文件路径` 导入。工具开关和计费方式在 JSON 里修改。角色规则和停派线可以直接在 Desk 编辑，保存后再预览。

```sh
autoswarm roles --summary
autoswarm roles --role deputy
autoswarm preview --role ordinary
```

优先级数字越小越靠前。同级外派按**本周额度剩余百分比减去本周时间剩余百分比**排序，同端候选保留原位。任一已知周期的余额低于停派线、额度未知或过期、按量计费时，都不会自动派给该外部候选。

要实际运行，在项目目录准备 `task.txt`，执行 `autoswarm run --role ordinary --input task.txt`。若选中 `external`，会把任务交给对应 CLI 并可能消耗额度。返回 `ask` 时需要用户决定。

### 额度耗尽后的接续

首次通过 `run --role` 派给 Codex 或 Claude Code 的执行任务，在原生事件确认断额后，最多自动改派一次。前台命令会等接手方返回。后台任务由主控正常 `wait` 收取时触发。使用 `wait --any` 时，收到 `handoff_started` 后继续等待新的 `call_id`。

断点包含可获取的计划步骤、近期操作状态和相关文件路径。接手方在新会话里核对工作目录，无法继承原生会话的全部上下文。普通 HTTP 429、登录失败或模型回复里的文字都不会触发接续。

需要人工核对时，首派加 `--no-auto-handoff`。用 `autoswarm handoff CALL_ID` 查看断点，用 `wait --peek` 观察而不触发派发。点名派发、续聊和原生回调模式不会自动换人。

**想看实际界面**，可以在 Desk 设置中进入演示空间，打开「落地页改版 A/B」并展开子任务。演示空间只显示示例数据，个人设置和额度查询在退出演示后可用。

## 🧰 接入与开发

- [桌面端指南](desktop/README.zh-CN.md) · [实现架构](docs/architecture.zh-CN.md) · [配置与恢复](src/autoswarm/assets/references/setup.md)
- [能力与数据范围](src/autoswarm/assets/references/agent-capabilities.md) · [通信](src/autoswarm/assets/references/communication.md) · [审批与提问](src/autoswarm/assets/references/interactions.md)
- [贡献与本地验证](CONTRIBUTING.md) · [许可](LICENSE) · [上游项目](https://github.com/HKUDS/AutoSwarm)

<details>
<summary>安装 Skill 或更新已有安装</summary>

从同一环境执行 `autoswarm setup --host codex`，把 `codex` 换成实际宿主。该命令会安装 Skill 及其运行时。要保留独立副本可指定 `--skill-dir 路径`，再按返回的说明配置宿主。宿主需要支持执行本地命令。`autoswarm agents` 检查 CLI 是否可发现。`doctor --probe` 会实际调用模型并消耗额度。

升级前收齐活跃任务、保留本地改动，在 `personal` 分支执行 `git pull --ff-only`。从更新后的仓库重新安装包，再沿用原数据目录和宿主路径执行 setup。使用桌面端时也需要重新构建 Desk。

</details>

<details>
<summary>上游支持的 Agent 与本分支自动选人的范围</summary>

上游的点名派发支持下列工具。本分支自动选人支持同端、Codex、Claude Code 和 Antigravity。自动断额接续只由 Codex 或 Claude Code 的明确断额事件触发。各平台的数据范围见[能力说明](src/autoswarm/assets/references/agent-capabilities.md)。

<table width="100%">
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/codex.svg" width="48" height="48" alt=""><br><strong>Codex</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/claude-code.svg" width="48" height="48" alt=""><br><strong>Claude Code</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/opencode.svg" width="48" height="48" alt=""><br><strong>OpenCode</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/cursor.svg" width="48" height="48" alt=""><br><strong>Cursor</strong></p></td>
  </tr>
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/copilot.svg" width="48" height="48" alt=""><br><strong>GitHub Copilot CLI</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/muse.svg" width="48" height="48" alt=""><br><strong>Meta Muse Code</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/codebuddy.svg" width="48" height="48" alt=""><br><strong>CodeBuddy</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/hermes.svg" width="48" height="48" alt=""><br><strong>Hermes</strong></p></td>
  </tr>
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/nanobot.png" width="48" height="48" alt=""><br><strong>Nanobot</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/dsh.svg" width="48" height="48" alt=""><br><strong>DeepSeek Harness</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/grok.svg" width="48" height="48" alt=""><br><strong>Grok Build</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/kimi.png" width="48" height="48" alt="Kimi Code logo"><br><strong>Kimi Code</strong></p></td>
  </tr>
  <tr>
    <td align="center" width="25%"><p><img src="docs/assets/agents/jiuwen.svg" width="48" height="48" alt=""><br><strong>WorkSwarm</strong></p></td>
    <td align="center" width="25%"><p><img src="docs/assets/agents/antigravity.svg" width="48" height="48" alt=""><br><strong>Antigravity</strong></p></td>
  </tr>
</table>

</details>

## 🙏 致谢

感谢 [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm) 的维护者和所有贡献者。本分支由 [FunekoZ](https://github.com/FunekoZ) 维护，保留上游 [MIT 许可与原始版权声明](LICENSE)。

<details>
<summary>上游贡献者与论文引用</summary>

<!-- contributors:start -->
<p>
<a href="https://github.com/chaohuang-ai" title="chaohuang-ai"><img src="https://avatars.githubusercontent.com/u/204865953?v=4&amp;s=48" width="48" height="48" alt="chaohuang-ai"></a>
<a href="https://github.com/cgycorey" title="cgycorey"><img src="https://avatars.githubusercontent.com/u/4724788?v=4&amp;s=48" width="48" height="48" alt="cgycorey"></a>
<a href="https://github.com/CatJuly" title="CatJuly"><img src="https://avatars.githubusercontent.com/u/83827003?v=4&amp;s=48" width="48" height="48" alt="CatJuly"></a>
<a href="https://github.com/candledragle" title="candledragle"><img src="https://avatars.githubusercontent.com/u/8554586?v=4&amp;s=48" width="48" height="48" alt="candledragle"></a>
<a href="https://github.com/pengpengyi92" title="pengpengyi92"><img src="https://avatars.githubusercontent.com/u/74917296?v=4&amp;s=48" width="48" height="48" alt="pengpengyi92"></a>
<a href="https://github.com/XuanTuWang" title="XuanTuWang"><img src="https://avatars.githubusercontent.com/u/147527217?v=4&amp;s=48" width="48" height="48" alt="XuanTuWang"></a>
<a href="https://github.com/amrsorne" title="amrsorne"><img src="https://avatars.githubusercontent.com/u/17487127?v=4&amp;s=48" width="48" height="48" alt="amrsorne"></a>
<a href="https://github.com/elsahafy" title="elsahafy"><img src="https://avatars.githubusercontent.com/u/90521032?v=4&amp;s=48" width="48" height="48" alt="elsahafy"></a>
<a href="https://github.com/RamanJamal1" title="RamanJamal1"><img src="https://avatars.githubusercontent.com/u/190144430?v=4&amp;s=48" width="48" height="48" alt="RamanJamal1"></a>
<a href="https://github.com/Zjt127128" title="Zjt127128"><img src="https://avatars.githubusercontent.com/u/77872034?v=4&amp;s=48" width="48" height="48" alt="Zjt127128"></a>
</p>
<!-- contributors:end -->

[AutoSwarm: Automating Agent Swarms](https://arxiv.org/abs/2610.33048)

```bibtex
@misc{li2026autoswarm,
      title={AutoSwarm: Automating Agent Swarms},
      author={Zhonghang Li and Zongwei Li and Chao Huang},
      year={2026},
      eprint={2610.33048}
}
```

</details>
