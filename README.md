# InfiniCodeAgent

面向 **2026 秋季人工智能大赛 · Agent 赛道赛题一（仓库级自主功能开发智能体）** 的极简、低 Token 开销自主编程智能体，基于 **InfiniLM** 推理引擎（指定模型 `Qwen3.8-27B`）与 **`@earendil-works/pi-coding-agent`（`0.80.10`）** 二次开发。

## 设计目标

围绕竞赛三个评分维度进行针对性设计：

| 评分维度 | 设计要点 |
| --- | --- |
| **功能完成度** | 原生 `read / bash / edit / write` 四工具闭环，直接修改目标仓库文件并运行测试验证。 |
| **原有功能兼容性** | 系统提示词强调保留既有 API / 导出符号与存量测试、改动最小化；运行结束自动采集 `git status --short` 与 `git diff --stat`。 |
| **推理资源开销（核心优化）** | 针对 `Qwen3.8-27B` 必须 `--disable-prefix-caching` 的特性：极简 System Prompt + 4 工具面 + 工具输出 65%/35% 首尾截断 + `reasoning_effort` 梯度映射 + 轮数 / Token 预算硬熔断。 |

## 系统架构

```text
run_agent.sh --repo-path <dir> --task-file <file> --output-dir <dir>
   |  validate required flags; build/locate dist/src/runner.js
   v
dist/src/runner.js
   |  - isolate PI_CODING_AGENT_DIR = <output-dir>/.pi_runtime/agent
   |  - auto-discover GET /v1/models -> data[0].id (or --model-id)
   |  - render models.json from config/models.template.json
   |  - POSIX process-group timeout: SIGTERM -> 5s -> SIGKILL (exit 124)
   |  - parse NDJSON event stream -> agent.log / summary.json
   v
pi --mode json --print --no-session --offline --no-approve ...
   --provider infinilm --model <id> --thinking <level>
   --extension dist/extensions/competition_guard.js
   --append-system-prompt prompts/system_append.md
   |  - built-in 4 tools: read / bash / edit / write
   |  - competition_guard: tool-output truncation, turn/token budget guard
   v  OpenAI-compatible /chat/completions
InfiniLM inference_server
   python3 -m infinilm.server.inference_server
   --tool-call-parser qwen3_coder --disable-prefix-caching
   (Qwen3.8-27B)
```

Pi 的原始 NDJSON 输出由 runner 逐行落盘到 `events.jsonl`，并汇总为 `agent.log` 与 `summary.json`。

## 基于开源框架的二次开发

上游框架以 npm 依赖原样引入（`package.json` 声明 `^0.80.0`，`package-lock.json` 锁定 `0.80.10`），全部二次开发代码集中于本仓库自有文件，便于竞赛提交与合规审阅：

- **基座框架**：`@earendil-works/pi-coding-agent`（`0.80.10`），提供 `pi` CLI、4 个内置工具与扩展事件机制。
- **`src/runner.ts`**：无头编排器——`/v1/models` 自动发现模型、渲染隔离的 `models.json`（权限 `0600`）、NDJSON 到 `agent.log` / `summary.json` 的遥测汇总、POSIX 进程组超时控制（`SIGTERM` → 5 秒 → `SIGKILL`，退出码 `124`）、`PI_DRY_RUN=1` 干跑支持。
- **`extensions/competition_guard.ts`**：通过 Pi 扩展钩子实现 `tool_result` 65%/35% 首尾截断、`turn_start` / `message_end` 轮数与 Token 预算守卫（超限调用 `ctx.abort()`），并输出 `guard_events.jsonl` 遥测。
- **`config/models.template.json`**：InfiniLM `openai-completions` 兼容配置——`supportsStore: false`、`supportsDeveloperRole: false`、`supportsStrictMode: false`、`supportsReasoningEffort: true`、`supportsUsageInStreaming: true`、`thinkingFormat: "openai"`、`maxTokensField: "max_tokens"`、`thinkingLevelMap`。
- **`install.sh` / `start_model.sh` / `run_agent.sh` / `scripts/check_infinilm.sh`**：竞赛合规的零硬编码路径生命周期脚本（基于脚本自身路径定位仓库）。

## 目录结构

```text
InfiniCodeAgent/
├── install.sh                     # 环境检查 + 依赖安装 + 构建 + 就绪检查
├── start_model.sh                 # 启动 InfiniLM inference_server（强制禁用前缀缓存）
├── run_agent.sh                   # 竞赛 CLI 入口与参数校验
├── package.json                   # 依赖 pi-coding-agent ^0.80.0
├── package-lock.json              # 锁定 pi-coding-agent 0.80.10
├── tsconfig.json                  # TypeScript 编译配置（src + extensions -> dist）
├── config/
│   └── models.template.json       # InfiniLM provider 与兼容性模板
├── prompts/
│   └── system_append.md           # 低 Token 成本操作规则（附加系统提示词）
├── src/
│   └── runner.ts                  # 无头编排、模型发现、超时、日志与 summary
├── extensions/
│   └── competition_guard.ts       # 工具输出截断与轮数/Token 预算守卫
├── scripts/
│   └── check_infinilm.sh          # /health、/models 与工具调用冒烟检查
├── tests/
│   ├── demo_repo/
│   │   ├── calculator.py          # 演示仓库实现
│   │   └── test_calculator.py     # 演示仓库 unittest
│   ├── demo_task.md               # 演示任务说明
│   └── mock_e2e_test.py           # 无 GPU 端到端测试（真实 pi + Mock InfiniLM）
└── README.md
```

## 快速开始

### 1. 安装与构建

```bash
bash install.sh
```

脚本检查 Node.js >= 20 / npm / python3，安装依赖（存在 `package-lock.json` 时执行 `npm ci --ignore-scripts`），编译 TypeScript 到 `dist/`，检查 `infinilm` Python 包可导入性，并打印就绪清单。

离线或预烘焙环境示例：

```bash
SKIP_NPM_INSTALL=1 bash install.sh                      # 已有 node_modules 时跳过安装
OFFLINE_NPM_CACHE=/path/to/npm-cache bash install.sh    # 离线 npm 缓存（--offline --cache）
INFINILM_REPO_DIR=/path/to/InfiniLM bash install.sh     # 以可编辑方式安装 infinilm
```

### 2. 无 GPU 本地验证

```bash
# 完整端到端验证：真实 pi@0.80.10 + Mock InfiniLM 服务
python3 tests/mock_e2e_test.py

# 干跑：仅校验参数、模型发现、配置渲染与命令拼装，不调用模型
PI_DRY_RUN=1 ./run_agent.sh \
  --repo-path tests/demo_repo \
  --task-file tests/demo_task.md \
  --output-dir /tmp/dry_out
```

- `tests/mock_e2e_test.py` 覆盖 `scripts/check_infinilm.sh` 与 `run_agent.sh → runner → pi → competition_guard` 全链路：请求负载兼容性（无 `developer` 角色、无 `strict`、合法 `reasoning_effort`、合法工具调用配对）、超过 12000 字符的工具输出经 65%/35% 截断后回传模型、真实 `edit` 修改 `calculator.py`、`agent.log` / `guard_events.jsonl` / `summary.json` 与 git diff 采集。
- 干跑会生成 `agent.log` 与 `summary.json`（`status: "dry_run"`、`exitCode: 0`），不启动 `pi`，也不产出 `events.jsonl` / `guard_events.jsonl`。

### 3. 启动 InfiniLM 模型服务（GPU）

```bash
bash start_model.sh --model /path/to/Qwen3.8-27B --tp 2 --background
```

- `Qwen3.8-27B` BF16 权重约 52 GiB：单张 64 GB 卡可用于短上下文冒烟；32K 仓库级任务建议 2×64 GB、`TP=2`。
- 后台模式会写入 PID 文件（默认 `/tmp/infinilm_server.pid`）与日志（默认 `/tmp/infinilm_server.log`），并轮询 `http://127.0.0.1:8000/health`（默认最长等待 `WAIT_TIMEOUT_SEC=300` 秒）。
- 脚本始终追加 `--disable-prefix-caching`，默认 `--tool-call-parser qwen3_coder`。常见参数（`--device auto`、`--dtype bfloat16`、`--host 0.0.0.0`、`--port 8000`、`--attn flash-attn`、`--enable-paged-attn 1`、`--num-blocks 512`、`--block-size 256`、`--max-cache-len 32768`、`--max-new-tokens 8192`、`--extra-args "..."`）均可用同名环境变量覆盖。

服务就绪后校验接口与工具调用解析：

```bash
BASE_URL=http://127.0.0.1:8000/v1 bash scripts/check_infinilm.sh
```

脚本依次检查 `GET /health`、`GET /models`，并发送带 `get_version` 虚拟工具与 `reasoning_effort: "low"` 的最小 `chat/completions` 请求，验证 `qwen3_coder` 工具调用端到端可用（未解析出 `tool_calls` 时输出 `WARN` 与响应摘要）。

### 4. 运行 Agent

```bash
./run_agent.sh \
  --repo-path /workspace/repo \
  --task-file /workspace/task.md \
  --output-dir /workspace/output
```

`run_agent.sh` 校验 `--repo-path` 为目录、`--task-file` 为可读文件，自动创建输出目录；若 `dist/src/runner.js` 缺失则尝试执行 `npm run build`。以下参数可直接透传给 runner：`--base-url`、`--model-id`、`--api-key`、`--thinking-level`、`--max-turns`、`--max-tokens-budget`、`--max-tool-output-chars`、`--timeout-sec`、`--context-window`、`--max-tokens`。

## 输出产物

`--output-dir` 下生成：

| 文件 | 说明 |
| --- | --- |
| `agent.log` | 带 ISO 时间戳的结构化日志（竞赛要求）：Turn / Tool / Tokens、Assistant 摘要、stderr 转发与最终 Summary。 |
| `events.jsonl` | Pi `--mode json` 原始 NDJSON 事件流。 |
| `guard_events.jsonl` | 截断与预算守卫遥测：`guard_start`、`tool_truncated`、`turn_warning`、`turn_limit`、`token_limit`、`guard_end`。 |
| `summary.json` | 最终状态与指标：`status`、`exitCode`（`0` 成功 / `1` 错误 / `124` 超时）、`turns`、`toolCalls`、`promptTokens`、`completionTokens`、`totalTokens`、`gitStatus`、`gitDiffStat`、`elapsedMs`（另含 `repoPath`、`modelId`、`thinkingLevel`）。 |
| `.pi_runtime/agent/models.json` | runner 渲染的隔离 Pi 配置（权限 `0600`），由 `PI_CODING_AGENT_DIR` 指向。 |

`summary.json` 字段示例：

```json
{
  "status": "success",
  "exitCode": 0,
  "repoPath": "/workspace/repo",
  "modelId": "Qwen3.8-27B",
  "thinkingLevel": "medium",
  "turns": 3,
  "toolCalls": 2,
  "promptTokens": 1850,
  "completionTokens": 103,
  "totalTokens": 1953,
  "gitStatus": " M calculator.py",
  "gitDiffStat": " calculator.py | 8 ++++++++",
  "elapsedMs": 12345
}
```

## 配置与环境变量

环境变量提供默认值，同名 CLI 参数可覆盖；预算与截断变量同时传入 Pi 扩展进程。

| 环境变量 | 默认值 | 说明 |
| --- | --- | --- |
| `INFINILM_BASE_URL` | `http://127.0.0.1:8000/v1` | InfiniLM OpenAI 兼容接口地址（`--base-url`）。 |
| `INFINILM_MODEL_ID` | 空（自动发现） | 模型 ID；为空时请求 `/v1/models` 取 `data[0].id`，干跑固定为 `Qwen3.8-27B`（`--model-id`）。 |
| `INFINILM_API_KEY` | `infinilm-local` | Bearer API Key（`--api-key`）。 |
| `INFINILM_CONTEXT_WINDOW` | `32768` | 写入 `models.json` 的上下文窗口（`--context-window`）。 |
| `INFINILM_MAX_TOKENS` | `8192` | 写入 `models.json` 的单次生成上限（`--max-tokens`）。 |
| `PI_THINKING_LEVEL` | `medium` | 推理强度（`--thinking-level`），合法值 `off / minimal / low / medium / high / xhigh / max`（`none` 视作 `off`）；经 `thinkingLevelMap` 映射为 `reasoning_effort`：`off→none`、`minimal/low→low`、`medium→medium`、`high/xhigh/max→high`。 |
| `AGENT_MAX_TURNS` | `40` | 单次任务最大轮数（`--max-turns`）；达到 `maxTurns-3` 时记录 `turn_warning`，超过 `maxTurns` 调用 `ctx.abort()`。 |
| `AGENT_MAX_TOKENS_BUDGET` | `200000` | 累计 Token 预算（`--max-tokens-budget`）；超出后调用 `ctx.abort()`。 |
| `AGENT_MAX_TOOL_OUTPUT_CHARS` | `12000` | 单个工具输出字符上限（`--max-tool-output-chars`）；超限按 65% 头部 + 35% 尾部截断并插入省略标记。 |
| `AGENT_TIMEOUT_SEC` | `1200` | 任务墙钟超时（`--timeout-sec`）；到期向 POSIX 进程组发送 `SIGTERM`，5 秒后 `SIGKILL`，结果记为 `timeout` / `124`。 |
| `PI_DRY_RUN` | 未设置（`0`） | 设为 `1` 时干跑：校验输入、发现模型、渲染 `models.json` 并记录将执行的 `pi` 命令，不调用模型。 |

补充：`PI_BIN` 可指定 `pi` 可执行文件路径（默认优先 `node_modules/.bin/pi`，否则回退到 `PATH` 中的 `pi`）。

## InfiniLM 与离线容器说明

### 模型与接口兼容性

- **必须禁用前缀缓存**：`Qwen3.8-27B` 为混合线性注意力 / 全注意力架构，线性注意力状态无法通过标准 paged KV prefix cache 还原，因此 `start_model.sh` **始终**传入 `--disable-prefix-caching`，避免错误或损坏的生成。无前缀缓存意味着每轮都要重算完整上下文，本项目围绕上下文体积与轮数做了专门压缩。
- **工具调用解析**：服务端默认使用 `--tool-call-parser qwen3_coder`，与模型工具调用输出格式匹配；可用 `scripts/check_infinilm.sh` 端到端验证。
- **兼容性配置**（`config/models.template.json`）：`api: "openai-completions"`、`supportsStore: false`、`supportsDeveloperRole: false`（不发送 `developer` 角色）、`supportsStrictMode: false`（不发送 `strict` 工具 schema）、`supportsReasoningEffort: true`、`supportsUsageInStreaming: true`、`thinkingFormat: "openai"`、`maxTokensField: "max_tokens"`、`thinkingLevelMap`。
- **Token 成本控制**：`prompts/system_append.md` 要求模型使用 `rg --files` / `rg -n` 精准检索、按行范围读取、优先局部 `edit`、避免重复读取与整段日志输出；配合 `competition_guard` 的 65%/35% 首尾截断、轮数与 Token 硬熔断，适配无前缀缓存场景。

### 无交互与离线运行

runner 以无头方式调用 Pi：`--mode json --print --no-session --offline --no-approve`，并设置 `PI_OFFLINE=1`；同时禁用 `--no-extensions --no-skills --no-prompt-templates --no-themes --no-context-files`，仅显式加载 `competition_guard` 扩展与 `prompts/system_append.md`。其中 `--print` 保证非交互执行自动退出，`--no-approve` 忽略目标仓库内不受信任的本地 `.pi` 配置，避免触发项目信任弹窗。

### 离线容器打包建议

- **预构建产物**：构建阶段执行 `bash install.sh`（或 `npm ci --ignore-scripts && npm run build`），镜像内保留 `node_modules/` 与 `dist/`；运行时设置 `SKIP_NPM_INSTALL=1`，或准备 `OFFLINE_NPM_CACHE` 目录配合 `--offline`。
- **运行时依赖**：Node.js >= 20、Python 3、`python3 -m infinilm.server.inference_server` 可导入并启动（可在构建期通过 `INFINILM_REPO_DIR` 可编辑安装 `infinilm`），并挂载本地 `Qwen3.8-27B` 权重。
- **路径与隔离**：脚本均基于自身路径定位仓库，无硬编码路径；输出目录需可写，Pi 配置隔离在 `<output-dir>/.pi_runtime/agent`，不污染全局环境。
- **资源建议**：BF16 权重约 52 GiB；单张 64 GB 卡适合短上下文冒烟，32K 仓库级任务建议 2×64 GB 配合 `TP=2`。
