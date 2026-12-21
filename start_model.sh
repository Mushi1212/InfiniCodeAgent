#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# Defaults (overridable via corresponding environment variables)
MODEL_PATH="${MODEL_PATH:-}"
DEVICE="${DEVICE:-auto}"
TP="${TP:-1}"
DTYPE="${DTYPE:-bfloat16}"
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
ATTN="${ATTN:-flash-attn}"
ENABLE_PAGED_ATTN="${ENABLE_PAGED_ATTN:-1}"
NUM_BLOCKS="${NUM_BLOCKS:-512}"
BLOCK_SIZE="${BLOCK_SIZE:-256}"
MAX_CACHE_LEN="${MAX_CACHE_LEN:-32768}"
MAX_NEW_TOKENS="${MAX_NEW_TOKENS:-8192}"
TOOL_CALL_PARSER="${TOOL_CALL_PARSER:-qwen3_coder}"
INFINILM_EXTRA_ARGS="${INFINILM_EXTRA_ARGS:-}"
MODEL_PID_FILE="${MODEL_PID_FILE:-/tmp/infinilm_server.pid}"
MODEL_LOG_FILE="${MODEL_LOG_FILE:-/tmp/infinilm_server.log}"
WAIT_TIMEOUT_SEC="${WAIT_TIMEOUT_SEC:-300}"
BACKGROUND=0

usage() {
  cat <<'EOF'
Usage: start_model.sh --model <path> [options]

  --model PATH          Model directory (or env MODEL_PATH) [required]
  --device DEV          Device (auto|cuda|cpu|...) [default: auto]
  --tp N                Tensor parallel size [default: 1]
  --dtype DTYPE         Weight dtype [default: bfloat16]
  --host HOST           Bind host [default: 0.0.0.0]
  --port PORT           Bind port [default: 8000]
  --attn ATTN           Attention backend [default: flash-attn]
  --enable-paged-attn 0|1   Enable paged attention [default: 1]
  --num-blocks N        Paged KV cache blocks [default: 512]
  --block-size N        Paged KV cache block size [default: 256]
  --max-cache-len N     Max KV cache length [default: 32768]
  --max-new-tokens N    Max generated tokens per request [default: 8192]
  --tool-call-parser P  Tool call parser [default: qwen3_coder]
  --extra-args "ARGS"   Extra args appended to inference_server
  --background          Launch in background, wait for /health, write PID/log files
  -h, --help            Show this help
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --model) MODEL_PATH="$2"; shift 2 ;;
    --device) DEVICE="$2"; shift 2 ;;
    --tp) TP="$2"; shift 2 ;;
    --dtype) DTYPE="$2"; shift 2 ;;
    --host) HOST="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --attn) ATTN="$2"; shift 2 ;;
    --enable-paged-attn) ENABLE_PAGED_ATTN="$2"; shift 2 ;;
    --num-blocks) NUM_BLOCKS="$2"; shift 2 ;;
    --block-size) BLOCK_SIZE="$2"; shift 2 ;;
    --max-cache-len) MAX_CACHE_LEN="$2"; shift 2 ;;
    --max-new-tokens) MAX_NEW_TOKENS="$2"; shift 2 ;;
    --tool-call-parser) TOOL_CALL_PARSER="$2"; shift 2 ;;
    --extra-args) INFINILM_EXTRA_ARGS="$2"; shift 2 ;;
    --background) BACKGROUND=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "[start_model] Unknown argument: $1" >&2; usage >&2; exit 1 ;;
  esac
done

if [ -z "$MODEL_PATH" ]; then
  echo "[start_model] ERROR: --model / MODEL_PATH is required." >&2
  usage >&2
  exit 1
fi

ARGS=(
  --model "$MODEL_PATH"
  --device "$DEVICE"
  --tp "$TP"
  --dtype "$DTYPE"
  --host "$HOST"
  --port "$PORT"
  --attn "$ATTN"
  --num-blocks "$NUM_BLOCKS"
  --block-size "$BLOCK_SIZE"
  --max-cache-len "$MAX_CACHE_LEN"
  --max-new-tokens "$MAX_NEW_TOKENS"
  --tool-call-parser "$TOOL_CALL_PARSER"
  # NOTE: Qwen3.8-27B is a hybrid linear-attention / full-attention model.
  # Its recurrent/linear state cannot be reconstructed from a standard paged
  # prefix KV cache, so prefix caching MUST be disabled to avoid incorrect or
  # corrupted generations. Always pass --disable-prefix-caching.
  --disable-prefix-caching
)

if [ "$ENABLE_PAGED_ATTN" = "1" ]; then
  ARGS+=(--enable-paged-attn)
fi

# shellcheck disable=SC2206
if [ -n "$INFINILM_EXTRA_ARGS" ]; then
  EXTRA_ARR=($INFINILM_EXTRA_ARGS)
  ARGS+=("${EXTRA_ARR[@]}")
fi

CMD=(python3 -m infinilm.server.inference_server "${ARGS[@]}")

echo "[start_model] Launching: ${CMD[*]}"

if [ "$BACKGROUND" -eq 0 ]; then
  exec "${CMD[@]}"
fi

nohup "${CMD[@]}" >"$MODEL_LOG_FILE" 2>&1 &
SERVER_PID=$!
echo "$SERVER_PID" >"$MODEL_PID_FILE"
echo "[start_model] Started in background (PID ${SERVER_PID}). Log: ${MODEL_LOG_FILE}, PID file: ${MODEL_PID_FILE}"

HEALTH_URL="http://127.0.0.1:${PORT}/health"
ELAPSED=0
while [ "$ELAPSED" -lt "$WAIT_TIMEOUT_SEC" ]; do
  if ! kill -0 "$SERVER_PID" 2>/dev/null; then
    echo "[start_model] ERROR: server process exited early. Last log lines:" >&2
    tail -n 40 "$MODEL_LOG_FILE" >&2 || true
    exit 1
  fi
  if curl -fsS "$HEALTH_URL" >/dev/null 2>&1; then
    echo "[start_model] Server is healthy at ${HEALTH_URL} (waited ${ELAPSED}s)."
    exit 0
  fi
  sleep 2
  ELAPSED=$((ELAPSED + 2))
done

echo "[start_model] ERROR: timed out after ${WAIT_TIMEOUT_SEC}s waiting for ${HEALTH_URL}." >&2
echo "[start_model] Last log lines:" >&2
tail -n 40 "$MODEL_LOG_FILE" >&2 || true
exit 1
