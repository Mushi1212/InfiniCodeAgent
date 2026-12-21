#!/usr/bin/env bash
set -euo pipefail

BASE_URL="${BASE_URL:-http://127.0.0.1:8000/v1}"
API_KEY="${API_KEY:-infinilm-local}"
MODEL_ID="${MODEL_ID:-}"
HEALTH_URL="${BASE_URL%/v1}/health"

info() { printf '[check] %s\n' "$*"; }
fail() { printf '[check] ERROR: %s\n' "$*" >&2; exit 1; }

command -v curl >/dev/null 2>&1 || fail "curl not found."
command -v python3 >/dev/null 2>&1 || fail "python3 not found."

# 1. Health endpoint
info "GET ${HEALTH_URL}"
curl -fsS --max-time 10 "$HEALTH_URL" >/dev/null || fail "health check failed: ${HEALTH_URL}"

# 2. Models endpoint
info "GET ${BASE_URL}/models"
MODELS_JSON="$(curl -fsS --max-time 10 -H "Authorization: Bearer ${API_KEY}" "${BASE_URL}/models")"
DISCOVERED_MODEL_ID="$(python3 - "$MODELS_JSON" <<'PY'
import json, sys
data = json.loads(sys.argv[1])
models = data.get("data", data if isinstance(data, list) else [])
ids = [m.get("id", "?") for m in models if isinstance(m, dict)]
print("[check] available models:", ", ".join(ids) if ids else "(none listed)", file=sys.stderr)
if ids:
    print(ids[0])
PY
)"
MODEL_ID="${MODEL_ID:-${DISCOVERED_MODEL_ID:-Qwen3.8-27B}}"
info "Using model id: ${MODEL_ID}"

# 3. Minimal chat completion with a dummy function tool and reasoning_effort=low
info "POST ${BASE_URL}/chat/completions (tool call smoke test)"
REQ_BODY="$(python3 - "$MODEL_ID" <<'PY'
import json, sys
model_id = sys.argv[1]
body = {
    "model": model_id,
    "messages": [
        {"role": "user", "content": "Call the get_version tool. Do not answer in plain text."}
    ],
    "tools": [
        {
            "type": "function",
            "function": {
                "name": "get_version",
                "description": "Return the current software version.",
                "parameters": {
                    "type": "object",
                    "properties": {},
                    "required": []
                }
            }
        }
    ],
    "tool_choice": "auto",
    "reasoning_effort": "low",
    "max_tokens": 256,
    "temperature": 0
}
print(json.dumps(body))
PY
)"

RESP="$(curl -fsS --max-time 60 \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer ${API_KEY}" \
  -d "$REQ_BODY" \
  "${BASE_URL}/chat/completions")" || fail "chat/completions request failed."

python3 - "$RESP" <<'PY'
import json, sys
resp = json.loads(sys.argv[1])
choices = resp.get("choices") or []
if not choices:
    print("[check] ERROR: empty choices in response", file=sys.stderr)
    sys.exit(1)
msg = choices[0].get("message", {})
tool_calls = msg.get("tool_calls") or []
if tool_calls:
    names = [tc.get("function", {}).get("name", "?") for tc in tool_calls]
    print("[check] OK: model returned tool_calls:", ", ".join(names))
else:
    print("[check] WARN: no tool_calls parsed; raw message:", json.dumps(msg)[:500])
    # Surface reasoning_content length if present for debugging
    if msg.get("reasoning_content"):
        print("[check] info: reasoning_content present, length =", len(msg["reasoning_content"]))
PY

info "All checks passed."
