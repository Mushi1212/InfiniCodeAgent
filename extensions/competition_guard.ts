import { appendFileSync, mkdirSync } from "node:fs";
import { join } from "node:path";

// Structural subset of @earendil-works/pi-coding-agent's ExtensionAPI.
// Pi supplies the implementation at load time. No SDK import is required.
type Usage = {
  input?: number;
  output?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  totalTokens?: number;
  total_tokens?: number;
};
type Block = { type: string; text?: string };
type Content = string | Block[];
interface Events {
  before_agent_start: unknown;
  turn_start: unknown;
  tool_result: { content?: Content; toolName?: string };
  message_end: { message?: { role?: string; usage?: Usage }; usage?: Usage };
  agent_end: unknown;
}
interface ExtensionAPI {
  on<K extends keyof Events>(
    name: K,
    handler: (event: Events[K], ctx?: { abort?: () => void }) =>
      void | (K extends "tool_result" ? { content: Content } : never),
  ): void;
}

function limit(name: string, fallback: number): number {
  const n = Number(process.env[name]);
  return Number.isSafeInteger(n) && n > 0 ? n : fallback;
}

function count(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : 0;
}

export default function competitionGuard(pi: ExtensionAPI) {
  const maxTurns = limit("AGENT_MAX_TURNS", 40);
  const maxTokensBudget = limit("AGENT_MAX_TOKENS_BUDGET", 200000);
  const maxToolOutputChars = limit("AGENT_MAX_TOOL_OUTPUT_CHARS", 12000);
  const logDir = process.env.AGENT_LOG_DIR;
  let started = Date.now();
  let turns = 0, totalTokens = 0, truncatedToolResults = 0, totalCharsSaved = 0;

  function notice(type: string, fields: Record<string, unknown>) {
    const line = JSON.stringify({ timestamp: new Date().toISOString(), type, ...fields });
    if (logDir) {
      try {
        mkdirSync(logDir, { recursive: true });
        appendFileSync(join(logDir, "guard_events.jsonl"), line + "\n");
        return;
      } catch {
        // Telemetry failures must never disable the limits.
      }
    }
    console.error("[guard]", line);
  }

  pi.on("before_agent_start", () => {
    started = Date.now();
    turns = totalTokens = truncatedToolResults = totalCharsSaved = 0;
    notice("guard_start", { maxTurns, maxTokensBudget, maxToolOutputChars });
  });

  pi.on("turn_start", (_, ctx) => {
    turns++;
    if (turns >= maxTurns - 3) notice("turn_warning", { turns, maxTurns });
    if (turns > maxTurns) {
      notice("turn_limit", { turns, maxTurns });
      ctx?.abort?.();
    }
  });

  pi.on("tool_result", ({ content, toolName }) => {
    let removed = 0, saved = 0;
    function shorten(text: string): string {
      if (text.length <= maxToolOutputChars) return text;
      // Reserve room for the omission notice whenever the limit allows it.
      const marker = (n: number) => "\n[... truncated " + n + " chars to protect context budget ...]\n";
      const available = maxToolOutputChars - marker(text.length).length;
      // A tiny configured limit may not even fit the marker itself.
      const keep = available >= 2 ? available : maxToolOutputChars;
      const head = Math.floor(keep * 0.65);
      const omitted = text.length - keep;
      const result = text.slice(0, head) + marker(omitted) + text.slice(text.length - (keep - head));
      removed += omitted;
      saved += Math.max(0, text.length - result.length);
      return result;
    }
    const updated = typeof content === "string" ? shorten(content) :
      Array.isArray(content) ? content.map(block =>
        block?.type === "text" && typeof block.text === "string"
          ? { ...block, text: shorten(block.text) } : block) : undefined;
    if (removed > 0 && updated !== undefined) {
      truncatedToolResults++;
      totalCharsSaved += saved;
      notice("tool_truncated", { toolName, removed, saved });
      return { content: updated };
    }
  });

  pi.on("message_end", ({ message, usage }, ctx) => {
    if (message?.role && message.role !== "assistant") return;
    const u = message?.usage ?? usage;
    if (!u) return;
    totalTokens += count(u.totalTokens ?? u.total_tokens) ||
      count(u.input ?? u.prompt_tokens) + count(u.output ?? u.completion_tokens);
    if (totalTokens > maxTokensBudget) {
      notice("token_limit", { totalTokens, maxTokensBudget });
      ctx?.abort?.();
    }
  });

  pi.on("agent_end", () => {
    notice("guard_end", {
      turns, truncatedToolResults, totalCharsSaved, totalTokens, elapsedMs: Date.now() - started,
    });
  });
}
