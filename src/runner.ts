import * as fs from "node:fs";
import * as path from "node:path";
import { spawn, spawnSync } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const parent = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const root = path.basename(parent) === "dist" ? path.dirname(parent) : parent;
const dryRun = process.env.PI_DRY_RUN === "1";

function parseOptions(argv: string[]) {
  const env = process.env;
  const options = new Map(Object.entries({
    "repo-path": "", "task-file": "", "output-dir": "",
    "base-url": env.INFINILM_BASE_URL || "http://127.0.0.1:8000/v1",
    "model-id": env.INFINILM_MODEL_ID || "",
    "api-key": env.INFINILM_API_KEY || "infinilm-local",
    "thinking-level": env.PI_THINKING_LEVEL || "medium",
    "max-turns": env.AGENT_MAX_TURNS || "40",
    "max-tokens-budget": env.AGENT_MAX_TOKENS_BUDGET || "200000",
    "max-tool-output-chars": env.AGENT_MAX_TOOL_OUTPUT_CHARS || "12000",
    "timeout-sec": env.AGENT_TIMEOUT_SEC || "1200",
    "context-window": env.INFINILM_CONTEXT_WINDOW || "32768",
    "max-tokens": env.INFINILM_MAX_TOKENS || "8192",
  }));
  for (let i = 0; i < argv.length; i += 2) {
    const flag = argv[i], value = argv[i + 1];
    if (!flag.startsWith("--") || !options.has(flag.slice(2))) throw Error("Unknown option " + flag);
    if (value === undefined || value.startsWith("--")) throw Error("Missing value for " + flag);
    options.set(flag.slice(2), value);
  }
  function get(key: string) {
    const value = options.get(key);
    if (!value?.trim()) throw Error("Missing --" + key);
    return value;
  }
  function positive(key: string) {
    const n = Number(get(key));
    if (!Number.isSafeInteger(n) || n <= 0) throw Error("--" + key + " requires a positive integer");
    return n;
  }
  const rawThinking = get("thinking-level");
  const thinkingLevel = rawThinking === "none" ? "off" : rawThinking;
  if (!["off", "minimal", "low", "medium", "high", "xhigh", "max"].includes(thinkingLevel)) {
    throw Error("Invalid --thinking-level " + rawThinking);
  }
  const timeoutSec = positive("timeout-sec");
  if (timeoutSec * 1000 > 2147483647) throw Error("--timeout-sec exceeds Node timer range");
  return {
    repoPath: path.resolve(get("repo-path")), taskFile: path.resolve(get("task-file")),
    outputDir: path.resolve(get("output-dir")), baseUrl: get("base-url").replace(/\/+$/, ""),
    modelId: options.get("model-id")?.trim(), apiKey: get("api-key"), thinkingLevel,
    maxTurns: positive("max-turns"), maxTokensBudget: positive("max-tokens-budget"),
    maxToolOutputChars: positive("max-tool-output-chars"), timeoutSec,
    contextWindow: positive("context-window"), maxTokens: positive("max-tokens"),
  };
}
type Options = ReturnType<typeof parseOptions>;

async function discover({ baseUrl, apiKey }: Options): Promise<string> {
  if (dryRun) return "Qwen3.8-27B";
  try {
    const response = await fetch(baseUrl + "/models", {
      headers: { Authorization: "Bearer " + apiKey }, signal: AbortSignal.timeout(10000),
    });
    if (!response.ok) throw Error("HTTP " + response.status);
    const body = await response.json() as { data?: { id?: unknown }[] };
    const id = body?.data?.[0]?.id;
    if (typeof id !== "string" || !id.trim()) throw Error("Missing data[0].id");
    return id;
  } catch (error) {
    throw Error("Model discovery failed at " + baseUrl + "/models (" + error + "). Set --model-id explicitly.");
  }
}

function writeModels(dir: string, options: Options, modelId: string) {
  const template = path.join(root, "config/models.template.json");
  const fallback = { providers: { infinilm: {
    baseUrl: "{{BASE_URL}}", apiKey: "{{API_KEY}}", api: "openai-completions",
    compat: { supportsStore: false, supportsDeveloperRole: false, supportsStrictMode: false,
      supportsReasoningEffort: true, supportsUsageInStreaming: true,
      thinkingFormat: "openai", maxTokensField: "max_tokens" },
    models: [{ id: "{{MODEL_ID}}", name: "InfiniLM ({{MODEL_ID}})", reasoning: true,
      thinkingLevelMap: { off: "none", minimal: "low", low: "low", medium: "medium",
        high: "high", xhigh: "high", max: "high" },
      input: ["text"] }],
  } } };
  const source = fs.existsSync(template) ? fs.readFileSync(template, "utf8") : JSON.stringify(fallback);
  const values: Record<string, string> = {
    BASE_URL: options.baseUrl, API_KEY: options.apiKey, MODEL_ID: modelId,
  };
  // Substitute in parsed strings so quotes and backslashes in credentials stay literal.
  const config = JSON.parse(source, (_, value: unknown) => typeof value === "string"
    ? value.replace(/{{(BASE_URL|API_KEY|MODEL_ID)}}/g, (_, key: string) => values[key]) : value);
  Object.assign(config.providers.infinilm.models[0], {
    contextWindow: options.contextWindow, maxTokens: options.maxTokens,
  });
  fs.writeFileSync(path.join(dir, "models.json"), JSON.stringify(config, null, 2) + "\n", { mode: 0o600 });
}

type Log = (line: string) => void;
type Fields = Record<string, unknown>;
function fields(value: unknown): Fields {
  return value && typeof value === "object" ? value as Fields : {};
}
function preview(value: unknown, limit = 500) {
  const text = typeof value === "string" ? value : JSON.stringify(value) ?? "";
  return (text.length > limit ? text.slice(0, limit) + "…" : text).replace(/\s+/g, " ");
}
function tokens(value: unknown) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : 0;
}

function trackEvents(log: Log) {
  const stats = { turns: 0, toolCalls: 0, promptTokens: 0, completionTokens: 0, totalTokens: 0 };
  let countedUsage = false;
  function consume(line: string) {
    let e: Fields;
    try { e = fields(JSON.parse(line)); }
    catch { log("[stdout] " + preview(line)); return; }
    const message = fields(e.message);
    switch (e.type) {
      case "turn_start":
        countedUsage = false;
        log("Turn " + ++stats.turns);
        break;
      case "tool_execution_start":
      case "tool_call":
        stats.toolCalls++;
        log("Tool " + (e.toolName ?? e.name ?? "?") + " " + preview(e.args ?? e.input ?? e.arguments));
        break;
      case "tool_execution_end":
      case "tool_result": {
        const result = fields(e.result);
        const content = result.content ?? e.content ?? e.result ?? "";
        const size = typeof content === "string" ? content.length : JSON.stringify(content).length;
        log("Tool " + (e.toolName ?? e.name ?? "?") + (e.isError || result.isError || e.error
          ? " error " + preview(e.error ?? content) : " ok") + " (" + size + " chars)");
        break;
      }
      case "message_end": {
        if (message.role && message.role !== "assistant") return;
        const content = message.content ?? e.content ?? message.text;
        const text = Array.isArray(content)
          ? content.map(part => fields(part).text ?? "").join(" ") : content;
        if (text) log("Assistant " + preview(text, 4000));
        if (message.errorMessage || message.stopReason === "error") log("Error " + preview(message.errorMessage));
        break;
      }
      case "error":
        log("Error " + preview(e.error ?? e.message ?? e));
        return;
      case "agent_end":
        log("Agent ended");
        if (stats.totalTokens) return;
        break;
      case "turn_end":
      case "usage":
        if (countedUsage) return;
        break;
      default:
        return; // Ignore streaming deltas and snapshots.
    }
    // Pi repeats the final assistant message on turn_end and agent_end.
    const u = fields(message.usage ?? e.usage);
    const input = tokens(u.input ?? u.prompt_tokens ?? u.promptTokens);
    const output = tokens(u.output ?? u.completion_tokens ?? u.completionTokens);
    const total = tokens(u.totalTokens ?? u.total_tokens) || input + output;
    if (!total) return;
    countedUsage = true;
    stats.promptTokens += input;
    stats.completionTokens += output;
    stats.totalTokens += total;
    log("Tokens +" + total + " (prompt +" + input + ", completion +" + output + ")");
  }
  return { stats, consume };
}

async function runPi(bin: string, args: string[], env: NodeJS.ProcessEnv, options: Options,
  log: Log, consume: (line: string) => void) {
  const events = path.join(options.outputDir, "events.jsonl");
  fs.writeFileSync(events, "");
  // A separate POSIX process group lets timeout signals reach active tools too.
  const grouped = process.platform !== "win32";
  const child = spawn(bin, args, {
    cwd: options.repoPath, env: { ...process.env, ...env }, detached: grouped,
    stdio: ["ignore", "pipe", "pipe"],
  });
  createInterface({ input: child.stdout, crlfDelay: Infinity }).on("line", line => {
    fs.appendFileSync(events, line + "\n");
    consume(line);
  });
  createInterface({ input: child.stderr, crlfDelay: Infinity }).on("line", line => log("[stderr] " + line));
  child.on("error", error => log("Pi process error " + error.message));

  function signal(name: NodeJS.Signals) {
    if (!child.pid) return;
    try {
      if (grouped) process.kill(-child.pid, name);
      else child.kill(name);
    } catch (error) { log(name + " failed " + error); }
  }
  let timedOut = false;
  let grace: NodeJS.Timeout | undefined;
  const timer = setTimeout(() => {
    timedOut = true;
    log("Timeout after " + options.timeoutSec + "s, sending SIGTERM");
    signal("SIGTERM");
    grace = setTimeout(() => {
      log("Timeout grace period expired, sending SIGKILL");
      signal("SIGKILL");
      child.stdout.destroy();
      child.stderr.destroy();
    }, 5000);
  }, options.timeoutSec * 1000);

  const code = await new Promise<number>(resolve => {
    child.once("close", (code, signal) => {
      if (signal) log("Pi terminated by " + signal);
      resolve(code === null || code < 0 ? 1 : code);
    });
  });
  clearTimeout(timer);
  clearTimeout(grace);
  return { exitCode: timedOut ? 124 : code, status: timedOut ? "timeout" : code ? "error" : "success" };
}

function git(cwd: string, ...args: string[]) {
  const result = spawnSync("git", args, { cwd, encoding: "utf8", timeout: 5000,
    env: { ...process.env, GIT_OPTIONAL_LOCKS: "0" } });
  return result.status === 0 ? result.stdout.trimEnd() : null;
}

async function main() {
  const options = parseOptions(process.argv.slice(2));
  const { repoPath, outputDir, taskFile, thinkingLevel } = options;
  const agentDir = path.join(outputDir, ".pi_runtime", "agent");
  fs.mkdirSync(agentDir, { recursive: true, mode: 0o700 });
  const started = Date.now();
  const logFile = path.join(outputDir, "agent.log");
  fs.writeFileSync(logFile, "");
  const log: Log = line => fs.appendFileSync(logFile, "[" + new Date().toISOString() + "] " + line + "\n");
  const { stats, consume } = trackEvents(log);
  let modelId = options.modelId;
  let result = { status: "error", exitCode: 1 };
  let gitStatus: string | null = null, gitDiffStat: string | null = null;
  try {
    if (!fs.statSync(repoPath).isDirectory()) throw Error("Invalid repository path " + repoPath);
    const task = fs.readFileSync(taskFile, "utf8").trim();
    if (!task) throw Error("Empty task file " + taskFile);
    modelId ||= await discover(options);
    writeModels(agentDir, options, modelId);
    const prompt = [
      "Repository root: " + repoPath,
      "Complete the task by editing files directly in this repository. Run relevant tests before exiting.",
      "Summarize your changes, verification results, and any remaining issues.",
      "", "Task:", task,
    ].join("\n");
    const localPi = path.join(root, "node_modules/.bin/pi");
    const bin = process.env.PI_BIN || (fs.existsSync(localPi) ? localPi : "pi");
    const compiled = path.join(root, "dist/extensions/competition_guard.js");
    const extension = fs.existsSync(compiled) ? compiled : path.join(root, "extensions/competition_guard.ts");
    const append = path.join(root, "prompts/system_append.md");
    const args = [
      "--mode", "json", "--print", "--no-session", "--offline", "--no-approve",
      "--no-extensions", "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files",
      "--provider", "infinilm", "--model", modelId, "--thinking", thinkingLevel,
      "--extension", extension,
      ...(fs.existsSync(append) ? ["--append-system-prompt", append] : []), prompt,
    ];
    const env = {
      PI_CODING_AGENT_DIR: agentDir, PI_OFFLINE: "1", AGENT_LOG_DIR: outputDir,
      AGENT_MAX_TURNS: String(options.maxTurns),
      AGENT_MAX_TOKENS_BUDGET: String(options.maxTokensBudget),
      AGENT_MAX_TOOL_OUTPUT_CHARS: String(options.maxToolOutputChars),
    };
    log("Pi cwd=" + repoPath + " model=" + modelId + " thinking=" + thinkingLevel);
    if (dryRun) {
      log("Environment " + JSON.stringify(env));
      log("Command " + JSON.stringify([bin, ...args]));
      result = { status: "dry_run", exitCode: 0 };
    } else {
      result = await runPi(bin, args, env, options, log, consume);
      gitStatus = git(repoPath, "status", "--short");
      gitDiffStat = git(repoPath, "diff", "--stat");
    }
  } catch (error) {
    log("Error " + error);
    console.error(String(error));
  }
  const summary = {
    ...result, repoPath, modelId, thinkingLevel, ...stats, gitStatus, gitDiffStat,
    elapsedMs: Date.now() - started,
  };
  log("Summary " + JSON.stringify(summary));
  fs.writeFileSync(path.join(outputDir, "summary.json"), JSON.stringify(summary, null, 2) + "\n");
  process.exitCode = result.exitCode;
}

main().catch(error => {
  console.error(String(error));
  process.exitCode = 1;
});
