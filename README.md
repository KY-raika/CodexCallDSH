# CodexCallDSH

让 Codex 自动判断哪些工作适合交给 **DeepSeek Harness**，用 `max` 思考强度执行，按任务名保留会话。Codex 验收实际产物，效果不佳就接手完成。你只需交代任务，无需追踪 ID，也无需逐轮转发结果。

[安装](#安装) · [任务分工](#当前模型与任务分工) · [调用示例](#调用示例) · [历史与迁移](#历史与迁移) · [工作原理](#工作原理) · [社区参考](#社区参考)

> 把这个目录里的 CSV 统一成一套列名，异常行单列，原文件保留。先做三份样本，核对通过再批量处理。

> 接着上次的 CSV 工作，只处理新增和上次失败的文件。

[SKILL.md](SKILL.md) 负责派单和验收规则。[dsh_task.py](dsh_task.py) 与本 README 同目录，调用官方 CLI 并记录每轮结果。[dsh_store.py](dsh_store.py) 管理本机设置、锁和迁移。安装目录只放程序和说明。**原生会话、派单、答案和交接摘要由你在本机另选目录保存。**

## 安装

需要 Python 3.10+、Git 和可运行的官方 DSH CLI。本项目的助手只用 Python 标准库。以下为 Windows x64 / PowerShell 7 示例。已验证 Node.js 26.15.0 LTS 和 DSH 0.3.0-rc.3。DSH 的版本与模型的版本独立更新。

### 1. 准备官方 DSH

已安装命令的用户可跳过安装。新版 DSH Desktop 也支持通过「应用 → 管理 dsh 命令」安装命令，退出桌面后仍可用。只用 CLI 即可派单和恢复会话。[桌面版说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/apps/desktop/README.zh.md)

```powershell
node --version
npm.cmd view '@deepseek-ai/dsh@0.3.0-rc.3' engines
$cliDir = 'E:\DeepseekDesktopCLI'
npm.cmd install --global --prefix $cliDir --no-audit --no-fund --ignore-scripts '@deepseek-ai/dsh@0.3.0-rc.3'
if ($LASTEXITCODE -ne 0) { throw '请检查 npm 的安装结果。' }
$dsh = Join-Path $cliDir 'dsh.cmd'
& $dsh --version
& $dsh headless --help
```

该版的 [Node 要求](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/apps/cli/package.json) 为 `^24.22.3 || >=26.13.1`。可从 [Node.js 官方网站](https://nodejs.org/en/download) 安装兼容的 LTS 版本。将 CLI 所在目录加入用户 PATH，或按第 3 步直接登记入口。

### 2. 安装这个 Skill

可在 Codex 中要求用 `$skill-installer` 安装 `https://github.com/KY-raika/CodexCallDSH` 的仓库根目录，指定名称 `codex-call-dsh`。也可以使用下面的命令，或将 [ZIP](https://github.com/KY-raika/CodexCallDSH/archive/refs/heads/main.zip) 解压到同一位置。确保 `SKILL.md` 直接位于该目录下。

```powershell
$skill = Join-Path $HOME '.agents\skills\codex-call-dsh'
git clone https://github.com/KY-raika/CodexCallDSH.git $skill
$job = Join-Path $skill 'dsh_task.py'
```

想把程序装在其他盘，可先把仓库放到例如 `E:\codexskills\CodexCallDSH`，再在 `$HOME\.agents\skills\codex-call-dsh` 建立指向它的目录联接。**选择一种方式即可**，避免重复安装。`agents/openai.yaml` 已允许自动匹配。新对话中也可以显式使用 `$codex-call-dsh`。

### 3. 选择历史目录和登录方式

```powershell
$job = Join-Path $HOME '.agents\skills\codex-call-dsh\dsh_task.py'
$dsh = 'E:\DeepseekDesktopCLI\dsh.cmd'
python $job configure --cli $dsh --history-dir 'D:\codex-dsh-history' --auth env
python $job status
```

| 登录方式 | 适用情况 |
| --- | --- |
| `--auth env`（默认） | 让 headless 从启动环境、项目的 `.env`、历史目录下的 `.env` 依次取得 `DEEPSEEK_API_KEY`。仅处理可信项目。 |
| `--auth desktop` | 已在 DSH 桌面端保存官方 API 密钥时，执行 `python $job configure --auth desktop`。通过 DSH 自带的凭据服务引用 `~/.dsh/.credentials.yaml`，不复制其中的密钥。使用默认官方端点。仅登录网页账号可能没有 API 密钥。 |

如需在自己的终端临时输入密钥，可用 `$env:DEEPSEEK_API_KEY = Read-Host 'DeepSeek API key' -MaskInput`。已启动的 Codex 不会继承另一终端的变量。不要将密钥贴进聊天、任务正文、仓库或笔记。`status` 检查本机配置和 CLI 版本，不验证余额或发起推理。[DSH headless 凭据说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/bundle/headless/README.zh.md) · [本地凭据服务](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/credentials/credentials-local/README.zh.md)

## 自动分工与交付

1. **Codex 主动判断。** 获得使用 DeepSeek 的授权后，遇到适合 DSH 的具体任务就调用。已能用现成脚本可靠完成的固定步骤直接跑脚本。首次处理大批量任务先验小样。普通对话和只查进度无需派单。
2. **主任务优先用最高强度。** 新建和续接均指定 `deepseek-official`、`deepseek-flash`、思考开启和 `max`。额外的标题生成等辅助请求可能使用不同设置。模型不支持或环境受限时由 Codex 接手。[DeepSeek 思考强度](https://api-docs.deepseek.com/zh-cn/guides/thinking_mode/)
3. **先验收，效果不好就接管。** 检查文件、测试、日志和实际差异。未达标时保留有效成果，以 `note --status takeover` 记录缺口，Codex 自己修完并复核。不要反复把同一难题退回 DSH。主观质量需要用户判断时，可以请用户看具体样本。
4. **整体交付。** DSH 的返回内容先记在本地。正常完成时只汇报整个任务的结果、交付位置和必要限制，不额外播报每次调用。需要决策、授权或遇到关键阻塞时及时沟通。

若希望 Codex 每次都主动判断，可把下面这段个人偏好放入自己的 `~/.codex/AGENTS.md` 或目标项目的 `AGENTS.md`。只在允许将相关资料交给 DeepSeek 的环境中启用。[Codex 项目指令](https://learn.chatgpt.com/docs/agent-configuration/agents-md)

```markdown
收到具体任务时，先参考 $codex-call-dsh 的能力说明。可交给 DeepSeek 且容易验收的工作主动调用 DSH，优先 max。
Codex 独立验收，效果不好就自己完成。平时将中间结果记在本地，整体完成后一次交付。
遵守用户对数据、权限和工具的限制。下游执行者不要递归派单。
```

<!-- DSH_MODEL_GUIDE_BEGIN -->
## 当前模型与任务分工

**DeepSeek-V4.1-Flash-1214**　·　2026-12-14 发布　·　2026-12-17 核对　·　官方 API 调用名 `deepseek-flash`

**优先把耗时、步骤多、结果容易核对的工作整批交给 DSH。** 例如让它复现构建失败、定位原因，获准修改后交回候选补丁和回归测试结果。任务如果还需要选择研究方法、判断业务规则或作出不可逆决定，Codex 先确定边界，再把能独立验收的部分交出去。

按用户提供的对比图，Flash 的终端工程成绩接近 GPT-6.2 Sol，电脑操作和自主查错在图中有数据的模型里得分靠前。自主科研与领先模型差距较大。**实际派单时，先核对模型路由。** `deepseek-flash` 会随官方更新而变化。模型版本不明或工具配置改变时，先用一项有已知答案的小任务验证。

| 任务 | 建议交给 DSH 的工作 | Codex 如何验收或接手 |
| --- | --- | --- |
| **优先派给 DSH** · 固定批处理 | 抽样归纳格式，写转换脚本，批量清洗表格、整理文件、合并日志，单列异常 | 对账输入、成功、跳过和失败数量，抽查边界样本。规则稳定后直接跑脚本 |
| **优先派给 DSH** · 终端与工程 | 按明确规格搭项目、排查构建失败、批量迁移接口、补测试、运行回归 | 核对改动范围、命令退出码和实际产物。跨模块设计取舍交回 Codex |
| **先定位再修复** · 未知 Bug | 在指定模块找可复现的问题，给出最小复现、失败用例和候选修复 | 用同一用例验证修复前失败、修复后通过，再跑相关回归。未复现的猜测标为待查 |
| **先试一条流程** · 桌面与办公 | 确认[电脑操作工具](https://api-docs.deepseek.com/zh-cn/guides/computer_use/)可用且获授权后，试做表单录入、报表导出、界面核对 | 先验收一个导出文件或一条记录，再扩大范围。发送、发布、删除等动作遵守原授权边界 |
| **拆出计算步骤** · 科研与仿真 | 按给定公式和参数复现实验、跑参数扫描、整理异常和绘图 | Codex 复核假设、单位、对照组与统计解释，独立判断结果能支持什么结论 |
| **用作交叉检查** · 研究数学 | 尝试另一种推导、搜索反例、做数值验证、列出证明缺口 | 逐步检查关键引理、边界条件和证明完整性。数值吻合只作为线索 |

**怎样读这些分数。** [DeepSeek 官方 12 月 14 日更新日志](https://api-docs.deepseek.com/zh-cn/updates/)与用户图中的五项 Flash 分数一致。官方编程评测使用 Claude Code 框架，OSWorld 使用 82 道离线题，THU-ResearchMath 使用 65 道私有研究数学题。下表是模型能力参考，本机 DSH 的成功率还需按实际任务验证。特别是 SWE-sweep，即使在图中领先，13.1 分也不足以说明它能找全未知缺陷。

<details>
<summary>查看五项基准的完整对比（用户提供，2026-12-14）</summary>

| 基准 | **DS Flash** | GPT-6.3 Astra | GPT-6.2 Sol | Claude Fable 5.2 | Claude Opus 5.5 | Gemini 4 Neon | Kimi K3.1 Pro |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Terminal-Bench 4.1 | **61.1** | 67.3 | 61.5 | 65.8 | 65.8 | 61.2 | 59.7 |
| Terminal-Bench Science 0.1 | **46.5** | 78.9 | 68.0 | 74.6 | 63.3 | 70.5 | 34.3 |
| SWE-sweep | **13.1** | — | 11.6 | 12.3 | 3.6 | 12.8 | — |
| OSWorld V2.1 | **83.3** | — | — | — | 81.8 | — | 79.6 |
| THU-ResearchMath | **65.7** | — | — | — | — | — | — |

其余模型的分数按原图转录，未逐项核验。横线表示原图没有数据，不能当作零分。各模型使用的工具和测试子集可能不同，只宜在同一行参考。原图没有提供其他模型的研究数学成绩，无法据此排名。

</details>

**后续更新**　收到新模型资料时，更新本节的版本、日期、来源、成绩和分工建议。调用名不变时，改这段 README 即可。若 API 调用名或强度参数变化，同步调整脚本和测试，验证新建与续接。保留评测条件与缺失项。若真实项目中的验收结果与跑分不一致，优先参考相同任务、相同工具配置下的实测记录。
<!-- DSH_MODEL_GUIDE_END -->

## 调用示例

以下示例都在**需要处理的项目根目录**运行。不要把存放许多无关项目的父目录当成工作区。`list`、`show`、`history` 在只有 Python 时也能用。

```powershell
$job = Join-Path $HOME '.agents\skills\codex-call-dsh\dsh_task.py'
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
python $job list
```

**① 先抽样。** 下面以已有 `input` 目录的项目为例。脚本通过标准输入传任务正文，便于传多行中文。

```powershell
@'
只读核对 input 顶层按文件名排序的前 3 个 CSV，仅检查表头。
以第一份的列名为基准。列出实际文件名、缺列、多列和无法解码的文件。
不读取数据行，不改文件，不提交或发布。遇到权限问题就报告。
不要再委派。结尾给出已查清单、检查依据、未查范围和建议的下一步。
'@ | python $job start csv-check --quiet
python $job show csv-check
```

**② Codex 复核并留下交接。** 对照实际文件后写入。下面的文件名和结论仅为示例，不能直接当作验证结果。每次调用自动记录 ID 和回答，验收摘要需要 Codex 根据证据写入。

```powershell
'已复核 a.csv、b.csv、c.csv 的表头。b.csv 缺 date。未改文件。下一步检查其余文件，仍以 a.csv 为准。' |
    python $job note csv-check --status paused
```

**③ 换天、换聊天后回看。** 回到相同项目目录，在新终端重新设置上面的 `$job` 和 UTF-8 编码。任务名忘了就先看列表。

```powershell
python $job list
python $job show csv-check
python $job history csv-check --last 3
```

**④ 确认范围后续做。** 用交接记录里的实际文件名替换示例，先核对中途是否有人增删或修改输入。

```powershell
'沿用原规则。跳过已核验且未变化的 a.csv、b.csv、c.csv，检查余下文件。只读，汇总差异和未查项。' |
    python $job resume csv-check --quiet
python $job show csv-check
```

要让 DSH 写入获准的输出，可单独给这一轮增加写权限。例如 `'只生成 output/report.md，若已存在就停。' | python $job resume csv-check --write`。**该开关允许工作区写入，文件名约束靠任务说明和事后检查。** 需要硬隔离时，先把允许处理的副本放到专用工作目录，并从第一轮起固定使用它。完成复核后用 `note ... --status done`，受阻用 `--status blocked`。交接笔记仅保存在本地，影响下一轮的决定要写入下一次派单。

**⑤ 效果不佳时停止派单。** 例如漏检了一批文件。先保存缺口，然后由 Codex 亲自补齐并复核。脚本会阻止这个别名被直接续接。只有用户明确要求再次交给 DSH 时才允许 `resume --retry`。

```powershell
'抽查发现漏检，已由 Codex 接手逐一核对。' | python $job note csv-check --status takeover
```

## 历史与迁移

**换盘时只改一个设置。** 请先退出占用该历史的 DSH、Web 和其他写入程序。下面示例将当前历史迁到 G 盘。新目录必须为空或尚未创建。

```powershell
$job = Join-Path $HOME '.agents\skills\codex-call-dsh\dsh_task.py'
python $job configure --history-dir 'G:\codex-dsh-history'
if ($LASTEXITCODE -ne 0) { throw '迁移未完成，请先查看错误信息。' }
python $job status
python $job list
```

- 先自动复制 `sessions`、`codex-tasks`、`attachments` 和 `storages`，再逐文件核对新旧目录的 SHA-256，校验通过才切换配置。**保留旧目录做备份**，后续只写新目录。旧目录不会随新目录同步。想再换回旧盘请指定新的空文件夹。
- 首次未指定时，脚本采用环境中的 `DSH_HOME`，否则用 `~/.dsh-codex`。Windows 用户目录在 C 盘时，默认记录也在 C 盘。执行 `configure` 后设置保存在 `~/.config/codex-call-dsh/config.json`，优先于环境变量。这里还会有锁文件。请用命令改路径，直接改配置或环境变量不会触发迁移。
- 配置为 `D:\codex-dsh-history` 时，任务和摘要放在 `D:\codex-dsh-history\codex-tasks`，DSH 原生会话放在同一历史根目录的 `sessions` 下。助手只为自己启动的进程设置 `DSH_HOME`。单独打开的桌面端有自己的数据目录和历史，不会自动合并。
- 不搬根目录里的 `.env`、凭据、插件和配置。若以前把密钥单独存到旧历史目录的 `.env`，请在新环境中重新提供凭据。`--auth desktop` 仍引用原凭据文件。历史本身可能含任务数据，请放在受控目录，避免同步到公开仓库。
- 目标非空、新旧目录嵌套、记录树包含链接、已配置的历史盘离线、写锁冲突或校验失败都会阻止切换。核对原因后用空目录重试。项目路径也参与检索，迁移历史目录不会改写项目路径。请在原项目根目录使用 `list` 或 `resume`。

### 查记录、查看原生会话和补登记

| 想知道什么 | 从哪里看 | 能看到什么 |
| --- | --- | --- |
| 上次做到哪了 | `python $job list` → `python $job show csv-check` | 当前项目的任务名、ID、最近一次派单、回答和 Codex 的验收笔记 |
| 过去每轮交代了什么 | `python $job history csv-check` | 本脚本经手的历次派单、最终回答、运行结果和手写交接。加 `--last 3` 只看最近三条 |
| 丢了本地登记，原会话还在吗 | `python $job discover` | 通过 `dsh acp` 的 `session/list` 分页查当前目录可恢复的根会话，不发新提示词。可能只有 ID 和目录 |
| 想像聊天一样看历史 | 运行 `python $job web`，用本机浏览器打开启动地址 | 本地浏览器界面，按 DSH 保存的会话浏览。可查看单列表、未分组、未命名和归档项 |
| 让 DSH 接着推理和工作 | `'新的明确任务' \| python $job resume csv-check` | 根据记录的精确 ID 恢复 DSH 上下文并发送新一轮，会产生模型请求 |

**保留两份不同用途的记录。** DSH 维护原生会话，长对话可能经过上下文压缩。脚本另存 `<历史目录>\codex-tasks\<项目路径哈希>\task-<任务名>\run-*.json`。命令会打印真实路径，便于人直接查看。脚本收到开头的 ID 就登记，随后更新最终状态。只保留本地派单、回答和笔记等交接信息，不复制整条事件流。会话标题、模型压缩摘要、Codex 验收结论各有用途。**只剩 ID 和摘要时，无法还原已经删除的原生会话。** [DSH 持久化机制](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/subsystems/persistence.zh.md) · [ACP 能力边界](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/acp/acp/README.zh.md)

**看 Web 时留意两件事。** 工作区归属另有登记，相同工作目录并不保证自动出现在同名分组。先等 headless 退出，再从同一个数据目录启动 Web，必要时重启本地 Web 服务刷新。首次启动链接带认证信息，留在自己的终端。若打开会话后遇到 `session/writer-held`，在原端结束占用再恢复。Windows 桌面点关闭可能只是隐藏窗口，必要时从托盘退出。不要删锁文件。[Web 启动说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/bundle/web-app/README.zh.md) · [工作区归属](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/subsystems/workspace.zh.md) · [侧栏显示规则](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/client/ui-workspace/README.zh.md)

**恢复遗漏的登记。** 如果你曾直接用 CLI 工作，或本地记录丢失，先 `discover`，通过原始输出或 Web 的内容确认目标。不要仅凭时间或目录猜测。将已确认的 ID 绑定到一个未使用的任务名。

```powershell
python $job discover
$sid = Read-Host '已核对的完整 DSH 会话 ID'
python $job bind csv-recovered $sid
python $job show csv-recovered
```

`bind` 不发送任务，也不会补录过去的全文。它会在当前目录的 ACP 列表中核实 ID，并阻止重复绑定。GUI 专用预设、子代理会话或正在占用的会话仍可能无法用 headless 续接。ACP 的 `session/resume` 不回放旧聊天，本版也没有 `session/load`。若日志确已丢失，应从交接摘要和实际产物重建任务，使用新名字并注明来源。

## 工作原理

脚本在每次 `headless` 调用时用临时 `--patch` 选择模型、思考强度和日志设置。下列两行仅展示官方会话协议。示例中的 `$task` 是本轮任务字符串，`$sid` 必须来自上一次的真实输出。两条命令分别代表首次和后续调用。直接运行会输出原始事件，且不会自动应用助手的历史路径、`max`、凭据或日志设置。

```powershell
# 新开一轮
$task | & $dsh headless --json --permission-mode read-only --approval-policy never -

# 续接另一轮，先回到原 cwd，使用相同的 DSH_HOME
$task | & $dsh headless --json --session-id $sid --permission-mode read-only --approval-policy never -
```

1. 从 stdout 逐行解析 JSON，stderr 单独处理。收到 `type=session` 就保存 `sessionId`、`cwd` 和启动时的 `DSH_HOME`。真实 ID 是 DSH 分配的，业务别名由外层登记。不要将 Codex 线程 ID 或自己取的名字传给 `--session-id`。
2. 以进程退出码 `0`、首尾 ID 一致、`type=final` 且 `reason.kind=completed` 为完成信号。结果在 `final.text`。脚本还要求答复非空。收到 `error`、缺少结尾或中断都要保留现场。一个工具成功返回，也可能报告某条命令失败。
3. 检查实际产物、执行范围和验收证据，再记录结论。应写文件时检查路径、内容和条数，查看是否有越界改动。例如只读会话可能拒绝写文件，而整轮仍能正常结束。大批量任务保存已处理文件清单、输入版本或校验值，避免重跑或漏做。独立批次用新名字，同一批次的新阶段沿用原会话。
4. `--approval-policy never` 会拒绝需要人工审批的操作。每轮显式指定权限，续接也一样。`read-only` 约束工具的文件写入，DSH 仍会保存会话，它也不保证网络隔离。不要为解决权限问题自动提高到完全访问。

[官方 CLI 参数](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/cli-help.md#dsh-headless) · [事件字段源码](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/bundle/headless/src/json-stream.ts) · [沙箱边界](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/docs/subsystems/sandbox.zh.md)

### 数据、费用和无人值守

这个版本默认可向符合条件的 DeepSeek 端点附带增量 `dsh_session_log`。脚本每次执行 headless 时通过临时 `--patch` 把 `session-log-deepseek` 的 `config.enabled` 设为 `false`，不改用户的配置文件。**正常推理仍要发送任务、上下文和相关工具结果**，其他反馈渠道有独立设置。日后用不同配置重新启用日志上传时，先前未确认的记录可能补传。不要把未获准外发的内容交给 DSH。原生历史与脚本记录都可能含敏感信息，请限制本地访问并按需备份。[官方会话日志说明](https://github.com/deepseek-ai/deepseek-harness/blob/dsh-v0.3.0-rc.3/packages/session/session-log-deepseek/README.zh.md)

`headless` 一次工作后退出，不会在 Codex 聊天结束后自动定时运行。固定流程可再接任务计划程序或 Codex 自动化，统一工作目录、数据目录、凭据和验收方式。脚本按项目串行派单，没有内置预算或超时。无人值守时应在外层限制时长与批次，检查失败后暂停。超时后先确认 DSH 子进程确实退出，再核对已写入的结果。一次派单可能触发多次模型请求，按实际模型账户计费。

### 如何验证

在仓库根目录运行下列测试。第一条仅用 Python 检查迁移、保留备份和离线保护。设置环境变量后会加测官方 CLI，用本机模拟模型服务和临时用户目录验证实际发出的思考参数、迁移后的原生上下文、交接摘要、重复任务和接管保护。命令中的 CLI 路径请按实际安装位置填写。

```powershell
python -B -X utf8 tests/test_cli.py -v
$env:CODEX_DSH_BIN = 'E:\DeepseekDesktopCLI\dsh.cmd'
$env:TEST_DSH_CLI = '1'
python -B -X utf8 tests/test_cli.py -v
```

`CODEX_DSH_BIN` 会覆盖已登记的 CLI 位置，可在独立终端里跑测试。测试不需要个人 API 密钥。真实模型质量仍需按任务独立验收。

## 社区参考

以下为第三方项目，依据其 README 评估，未安装或审计。先用官方 CLI 验证工作流，遇到具体需求再选插件。

| 需求 | 项目 | 取舍 |
| --- | --- | --- |
| 把派单和续接直接做成 Codex 工具 | [GEB-lab/dsh-codex-mcp](https://github.com/GEB-lab/dsh-codex-mcp) | `dsh_run` 和 `dsh_resume` 封装 headless，返回 ID、目录、结果。依赖 DSH 宿主和本地 MCP 服务。其 GUI 凭据说明与本次版本默认值有差异，需重新核实。 |
| 按名字续接、查摘要、在同一浏览器里看会话 | [BadAppleD/helpme-dsh](https://github.com/BadAppleD/helpme-dsh) | 提供 `session_name`、`dsh_sessions`、`dsh_session_get`，统一管理 Web 宿主。仅列出 macOS 和 Linux，Windows 原生环境不首选。 |
| 桌面保持打开，让 Codex 投递到正在使用的会话 | [heswy/dsh-plugin-codex-bridge](https://github.com/heswy/dsh-plugin-codex-bridge) | 由持有写锁的宿主排队投递，可把验证信息交回 Codex。项目注明适配旧版 DSH，需实测新版和 Windows 兼容性。 |
| 想从多个工具中搜索旧聊天和交接线索 | [Seroliya/session-history](https://github.com/Seroliya/session-history) | 提供本地搜索、轮次提纲和交接提要。属于历史检索工具。安装前核对它会读取哪些会话目录及新日志格式的支持情况。 |
