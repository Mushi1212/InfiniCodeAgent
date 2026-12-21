#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<'EOF'
Usage: run_agent.sh --repo-path <dir> --task-file <file> --output-dir <dir> [extra runner flags]

Required:
  --repo-path DIR       Target repository to modify
  --task-file FILE      Task description Markdown/text file
  --output-dir DIR      Directory for logs / artifacts (created if missing)

Optional (passed through to runner.js):
  --base-url URL        InfiniLM OpenAI-compatible base URL
  --model-id ID         Model id
  --thinking-level LVL  Reasoning effort (low|medium|high)
  --max-turns N         Max agent turns
  --max-tokens-budget N Max token budget
  --timeout-sec N       Wall-clock timeout in seconds
EOF
}

REPO_PATH=""
TASK_FILE=""
OUTPUT_DIR=""

# Validate the required competition flags without consuming extra args.
args=("$@")
i=0
while [ $i -lt ${#args[@]} ]; do
  case "${args[$i]}" in
    --repo-path)
      REPO_PATH="${args[$((i+1))]:-}"; i=$((i+2)) ;;
    --task-file)
      TASK_FILE="${args[$((i+1))]:-}"; i=$((i+2)) ;;
    --output-dir)
      OUTPUT_DIR="${args[$((i+1))]:-}"; i=$((i+2)) ;;
    -h|--help)
      usage; exit 0 ;;
    *)
      i=$((i+1)) ;;
  esac
done

if [ -z "$REPO_PATH" ] || [ -z "$TASK_FILE" ] || [ -z "$OUTPUT_DIR" ]; then
  echo "[run_agent] ERROR: --repo-path, --task-file and --output-dir are all required." >&2
  usage >&2
  exit 1
fi

if [ ! -d "$REPO_PATH" ]; then
  echo "[run_agent] ERROR: --repo-path is not a directory: ${REPO_PATH}" >&2
  exit 1
fi
if [ ! -r "$TASK_FILE" ] || [ ! -f "$TASK_FILE" ]; then
  echo "[run_agent] ERROR: --task-file is not a readable file: ${TASK_FILE}" >&2
  exit 1
fi

mkdir -p "$OUTPUT_DIR"

command -v node >/dev/null 2>&1 || { echo "[run_agent] ERROR: node not found." >&2; exit 1; }

RUNNER_JS="$SCRIPT_DIR/dist/src/runner.js"
if [ ! -f "$RUNNER_JS" ]; then
  echo "[run_agent] dist/src/runner.js missing; attempting 'npm run build'..." >&2
  if [ -f "$SCRIPT_DIR/package.json" ] && command -v npm >/dev/null 2>&1; then
    (cd "$SCRIPT_DIR" && npm run build) || {
      echo "[run_agent] ERROR: build failed and dist/src/runner.js still missing." >&2
      exit 1
    }
  fi
fi

if [ ! -f "$RUNNER_JS" ]; then
  echo "[run_agent] ERROR: runner not found at ${RUNNER_JS}. Run install.sh / npm run build first." >&2
  exit 1
fi

exec node "$RUNNER_JS" "$@"
