**原项目 [HKUDS/AutoSwarm](https://github.com/HKUDS/AutoSwarm)** · [原版介绍与用法](https://github.com/HKUDS/AutoSwarm/blob/main/README.zh-CN.md) · [安装指南](https://github.com/HKUDS/AutoSwarm/blob/main/README.zh-CN.md#安装)

# AutoSwarm · FunekoZ

[English](README.md)

## 为不同任务指定模型

你可以为子智能体自定义任务角色，并为每个角色指定模型。比如，让 GPT 负责编写代码，让 Gemini 负责编写文档和构建网页前端。

保存规则后，下次派发同类任务时，主智能体会按角色选用你指定的模型。你也可以给同一角色配置备用模型，在首选模型额度不足时接手。

![「界面与文稿」角色优先用 Gemini，备选为主智能体所在的工具](docs/assets/personal/roles-zh.png)

## 按额度选人

每个角色都能指定候选模型、优先级、推理强度和无人可派时的处理方式。候选可以来自当前工具、Codex、Claude Code 或 Antigravity。

- 优先级相同的外部候选中，周额度更富余的排在前面。例如，本周还剩 40% 的时间，额度还剩 60%，就有 20 个百分点的富余。
- 五小时与每周额度分别设停派线。任一已知周期低于界线，或读数过期、额度未知、账号按量计费，都不会自动派给该候选。
- `autoswarm preview --role ordinary` 预览常规任务的首选、备选和跳过原因，不发送任务。

## 额度耗尽后接续

首次用 `run --role` 派给 Codex 或 Claude Code 的子任务，在原生工具确认断额后，最多自动改派一次。接手方在原目录打开新会话，根据原任务、计划、操作记录和文件路径核对进度，再继续剩余工作。指令有变、权限无法保留或没有合适人选时，保留断点供主智能体核对。

![演示任务中，Codex 已检查导航和按钮，Antigravity 接续检查窄屏表单](docs/assets/personal/handoff-zh.png)

前台任务直接等待接手结果，后台任务在主智能体用 `wait` 收取结果时检查是否需要接续。首派加 `--no-auto-handoff` 可改为手动核对。

## 在 Desk 里管理派发

左侧栏的「子智能体配置」可以自定义角色、选择模型、设置「先问我」规则和预览派发。它上方的「额度与用量」可以查看订阅余额、近七天本机用量，并调整各平台的额度停派线。

[查看新增界面和配置方法](desktop/README.zh-CN.md) · [角色配置示例](docs/examples/dispatch.json)

以上功能随本仓库的 `personal` 分支源码提供。按上游指南安装时，请使用本仓库地址 `https://github.com/FunekoZ/AutoSwarm.git`。

<!-- contributors:start -->
<!-- contributors:end -->
