<p align="center">
  <img src="./assets/logo.svg" width="96" height="96" alt="Parallax Logo" />
</p>

<h1 align="center">Parallax（视差）</h1>

<p align="center">
  <strong>Antigravity（Gemini）× OpenAI Codex CLI（GPT）双脑协同插件</strong><br/>
  <em>双视角交叉观测 · 严格分工制衡 · 零项目仓库污染</em>
</p>

<p align="center">
  <a href="./README.md">English</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#五档协作模式">五档模式</a> ·
  <a href="#模型与思考强度配置">配置说明</a> ·
  <a href="#安全与通用化设计">安全与隐私</a>
</p>

---

## 为什么做 Parallax？

在天文学中，**视差（Parallax）** 通过从两个分离的观测点看同一颗星，消除平面错觉、测出真实深度。单模型 Agent 开发常常存在盲区：偏发散的规划模型可能低估工程边界，而偏稳健的编码模型有时过于保守，甚至倾向用防御性代码掩盖根因。

**Parallax** 将两种互补的“模型性格”固化为一套标准化的 Antigravity 插件：
- **Antigravity（Gemini，自动跟随当前会话模型）**：架构师、总指挥、人类可读文档作者与独立审计员。
- **OpenAI Codex CLI（GPT，可自由配置模型与思考强度）**：主程（负责全部工程与测试代码）、只读独立共创者与压力测试员。

### 核心特性

- **平时零打扰，随手一键唤起**：插件不包含全局常驻 `rules/`，日常对话 100% 保持纯 Antigravity；输入 `/parallax` 或自然语言提及双脑协作后才激活。
- **整场粘性 + 每轮自动模式识别**：激活一次后，后续每轮自动识别该停留在当前模式、跨模式切换（如 `Design` → `Milestone` → `Review`），还是由 Antigravity **本地秒回纯追问**（不浪费 Codex 调用），并严守**只读 → 写代码授权边界**。
- **严格分工制衡**：所有工程/测试代码均由 Codex CLI 编写与自测；Antigravity 独立审阅未暂存、已暂存与新增未跟踪文件的完整增量，并撰写面向人类的方案/审计报告。
- **硬保障零仓库污染**：全部 Prompt、JSONL 日志、结构化回包和桥接器自动维护的 `STATE.json` 均存在 Antigravity 会话临时目录中（桥接器程序化拒绝落在目标仓库内的 `--state-dir`）。
- **深度原生 Codex CLI 能力**：支持 `--output-schema`（5 套严格 JSON Schema + 内置 Schema 与语义一致性校验）、按子任务边界复用的工作区绑定 `codex exec resume`（子任务内热续接免重读、子任务闭环后带精炼交接摘要切新、`Review` 保持 `--ephemeral` 独立盲审）、原生 `codex exec review`、`codex debug models` 与版本自适应 `codex doctor`。
- **跨平台纯标准库零依赖**：桥接器 `codex_bridge.py` 100% 基于 Python 3.8+ 标准库，支持 **Windows / macOS / Linux**，兼容自定义/本地 OSS Provider，并提供 `/parallax init` 自动化初始化。

---

## 五档协作模式

无需背诵模式名，直接输入 `/parallax <你的需求>` 即可自动路由，也可以显式指定模式：

| 类别 | 模式 | 双脑配合方式 | 典型场景 |
| :--- | :--- | :--- | :--- |
| **只读不改码** | **`Design`（双盲共创）** | 默认**双盲独立发散**（双方基于中立问题简报各自独立构思，互不锚定）→ 必经 Round 2 交叉评议、创新融合与实证压测（Schema 同等要求结构化 `proposals` 与带证据 `objections`）→ 分歧/新融合方案自动触发 Round 3 收敛 → Antigravity 合题并标明创意来源 | 新课题构思、系统架构设计、科研实验方案、技术选型 |
| **只读不改码** | **`Review`（双盲审计）** | 原生 `codex review` 或结构化只读审计与 Antigravity 独立审阅并行 → 去重合并，区分共识高危与单方发现 | 合并前 PR 审计、未提交改动检查、科研代码防数据泄露核查 |
| **只读 → 授权修复** | **`Debug`（根因猎手）** | 默认先走只读 **`Diagnose`**（2–4 个竞争性假设证伪定位根因）；获得明确修复授权后才进入 **`Fix`（`workspace-write`）** 做最小修复 + 回归测试 | 疑难 Bug、训练不收敛/指标异常、偶现故障、性能瓶颈 |
| **动手写代码** | **`Quick`（轻量单闭环）** | Antigravity 给清晰 Spec 与验收条件 → Codex 编码并自测 → Antigravity 独立审计完整改动与门禁（最多 3 轮） | 单功能开发、工具脚本、局部重构、补单测 |
| **动手写代码** | **`Milestone`（里程碑攻坚）** | 拆 `M1..Mn`，每阶段走完：Preflight 反审 → 编码/实验 → 硬门禁验收 → 独立审计 → Checkpoint（可叠加 `/goal`） | 完整工程系统、多阶段科研实验与通宵自动化推进 |

> **多轮安全边界**：认可 `Design` 方案只会冻结契约，**不会**偷偷开始改代码——只有在你明确提出实现/修复要求时才会进入写模式；中间穿插的纯追问（“为什么选 Redis？”、“第 2 个测试报什么错？”）由 Antigravity 本地直接回答，不会误调 Codex。随时说“退出 Parallax”即可切回纯单脑。

---

## 快速开始

### 前置条件
- [Google Antigravity](https://antigravity.google)
- **Python 3.8+**
- **Git**（用于安装/更新插件及 Git Diff 审计能力）
- **OpenAI Codex CLI** —— 或本机有常见包管理器（`npm` / `pnpm` / `bun` / macOS Homebrew），`/parallax init` 可自动安装并更新到最新版

### 1. 安装插件

将本仓库克隆到 Antigravity 的全局插件目录即可：

**macOS / Linux：**
```bash
git clone https://github.com/ljn24/Parallax.git ~/.gemini/config/plugins/parallax
```

**Windows (PowerShell)：**
```powershell
git clone https://github.com/ljn24/Parallax.git "$env:USERPROFILE\.gemini\config\plugins\parallax"
```

Antigravity 会自动加载该插件，下一轮对话即可直接使用 `/parallax`。

### 2. 一键自动化初始化（首次推荐）

在 Antigravity 对话框输入：
```text
/parallax init
```

Parallax 会自动完成：
1. 检测并自动安装 / 更新 **OpenAI Codex CLI** 到最新版本。
2. 探测 CLI 所需能力（`--output-schema`、`--json`、`resume`、`exec review`、`doctor`）以及网络连通性。
3. 检查登录状态（**仅在未登录时**暂停提示你运行 `codex login`、`codex login --device-auth` 或配置 API Key / 自定义 Provider）。
4. 通过 `codex debug models` 实时拉取可用 GPT 模型与对应思考强度，弹窗供你点选保存默认项。
5. 使用你生效的配置执行一次只读 Schema 冒烟测试，验证端到端畅通。

### 3. 开始协作

```text
/parallax 帮我设计一个高并发任务队列的架构方案
/parallax 审查当前未提交的改动，重点检查边界条件和潜在数据泄露
/parallax 给 /v2/orders 接口加上游标分页并补齐单元测试
/parallax 排查为什么验证集 loss 在第 12 个 epoch 后突然发散
```

结合 `/goal` 进行多阶段无人值守推进：
```text
/goal /parallax milestone 按设计方案依次完成 M1 到 M3 里程碑
```

---

## 模型与思考强度配置

- **Gemini（Antigravity）侧**：直接沿用你当前对话所选的模型与思考强度，无需额外配置。
- **GPT（Codex CLI）侧**：采用简洁的三层优先级（由高到低）：
  1. **本轮 / 本会话口头临时覆盖**（例如在对话里说“这次用 `gpt-X`，思考强度调到 `xhigh`”）
  2. **用户级持久化配置**（`~/.config/parallax/config.json`，通过 `/parallax config` 修改，不会污染插件仓库或业务项目）
  3. **继承 Codex 默认配置**（`inherit`，直接沿用 `~/.codex/config.toml`）

### 常用配置与维护命令

| 命令 | 说明 |
| :--- | :--- |
| `/parallax init` | 全自动初始化：更新/安装最新版 Codex CLI、校验登录与连通性、交互式配置模型与思考强度、跑冒烟测试 |
| `/parallax config` | 查看或修改默认 GPT 模型与思考强度 |
| `/parallax doctor` | 纯只读环境体检（二进制、版本、能力、登录/Provider 与网络） |
| `/parallax update` | 将 **OpenAI Codex CLI** 更新到最新版本（不改动 Parallax 插件本身） |

### 更新与卸载 Parallax 插件

- **更新 Parallax 插件**：
  ```bash
  git -C ~/.gemini/config/plugins/parallax pull
  ```
  *（Windows PowerShell：`git -C "$env:USERPROFILE\.gemini\config\plugins\parallax" pull`）*
- **禁用或卸载**：在 Antigravity 的插件管理页一键开关或卸载，或直接删除 `~/.gemini/config/plugins/parallax` 目录。
- **可选清理本地偏好**：如需一并清理本地配置，删除 `~/.config/parallax/config.json` 即可。

---

## 安全与通用化设计

我们明确区分 **桥接器代码硬保障** 与 **总控协议约定**：

### 桥接器代码硬保障（`codex_bridge.py`）
- **默认完全不干预代理**：`proxy_mode` 默认为 `"inherit"`，绝不硬编码代理端口，也不读取系统注册表修改代理；原生尊重 `HTTP_PROXY` / `HTTPS_PROXY` / `NO_PROXY` 及 Codex 原生 `~/.codex/.env`。
- **只读沙箱硬锁**：`Design` / `Review` / `Preflight` 与原生 `review` 永远强制 `read-only` 沙箱；写模式默认 `workspace-write`，遇到沙箱错误绝不静默升级为 `danger-full-access`。
- **防跨仓续聊与防污染**：程序化拦截跨工作区 `resume`、对 `--ephemeral` 会话的 `resume`、落在目标仓库内部的 `--state-dir` 以及重复 `--run-id` 覆盖。
- **凭证卫生与脱敏**：不读取或存储 OpenAI 登录凭证（`auth.json` Token / API Key）；若用户在本地 `config.env` 中配置了可选环境变量，诊断输出自动脱敏为 `<redacted>` 且绝不透传给包安装/更新子进程。
- **分层验收回包**：显式拆分 `process_ok`、`output_valid`、`schema_errors`、`task_status`、`semantic_warnings` 与 `gates_passed`。

### 总控协议保障（`SKILL.md` / `references/`）
- **只读 → 写代码授权闸门**：绝不因用户称赞或认可设计方案就擅自改代码。
- **自动熔断与人工确认闸门**：同一子任务连续打回 3 轮或遇到 `blocked` 自动熔断升级给用户拍板；删数据、解锁盲测集、推送远端等不可逆操作前强制人工确认。

---

## 运行测试

```bash
python3 -W error -m unittest discover -s tests -v
```

### 本地开发联调（热重载）

如果你想直接在本地仓库修改 Parallax 而无需反复复制到 `~/.gemini/config/plugins/`，可以在 `~/.gemini/config/plugins.json` 中注册仓库所在父目录：

```json
{
  "entries": [
    {
      "path": "/path/to/parent/folder",
      "include_only": ["Parallax"]
    }
  ]
}
```

取消本地挂载只需从 `~/.gemini/config/plugins.json` 移除对应条目即可。

## 开源协议

[MIT](./LICENSE)
