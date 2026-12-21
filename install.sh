#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

info()  { printf '[install] %s\n' "$*"; }
warn()  { printf '[install] WARN: %s\n' "$*" >&2; }
fail()  { printf '[install] ERROR: %s\n' "$*" >&2; exit 1; }

# --- 1. Check required tooling ---
command -v node >/dev/null 2>&1 || fail "node not found. Please install Node.js >= 20."
NODE_MAJOR="$(node -p 'process.versions.node.split(".")[0]' 2>/dev/null || echo 0)"
if [ "${NODE_MAJOR}" -lt 20 ]; then
  fail "Node.js >= 20 is required, found $(node -v)."
fi
info "node $(node -v) detected"

command -v npm >/dev/null 2>&1 || fail "npm not found."
info "npm $(npm -v) detected"

command -v python3 >/dev/null 2>&1 || fail "python3 not found."
info "python3 $(python3 --version 2>&1) detected"

# --- 2. Install Node dependencies ---
if [ "${SKIP_NPM_INSTALL:-0}" = "1" ] && [ -d "$SCRIPT_DIR/node_modules" ]; then
  info "SKIP_NPM_INSTALL=1 and node_modules exists, skipping npm install"
else
  NPM_ARGS=(--ignore-scripts)
  if [ -n "${OFFLINE_NPM_CACHE:-}" ]; then
    info "Using offline npm cache: ${OFFLINE_NPM_CACHE}"
    NPM_ARGS+=(--offline --cache "${OFFLINE_NPM_CACHE}")
  fi
  if [ -f "$SCRIPT_DIR/package-lock.json" ]; then
    info "Running npm ci ${NPM_ARGS[*]}"
    npm ci "${NPM_ARGS[@]}"
  else
    info "Running npm install ${NPM_ARGS[*]}"
    npm install "${NPM_ARGS[@]}"
  fi
fi

# --- 3. Build TypeScript ---
if [ -x "$SCRIPT_DIR/node_modules/.bin/tsc" ] || [ -f "$SCRIPT_DIR/node_modules/typescript/bin/tsc" ]; then
  info "Building TypeScript project..."
  npm run build
else
  warn "typescript not found in node_modules; skipping build (run 'npm run build' after installing dependencies)."
fi

# --- 4. Check InfiniLM Python package ---
if python3 -c "import infinilm" >/dev/null 2>&1; then
  info "Python package 'infinilm' is importable."
elif [ -n "${INFINILM_REPO_DIR:-}" ]; then
  if [ -d "${INFINILM_REPO_DIR}" ]; then
    info "Installing infinilm in editable mode from ${INFINILM_REPO_DIR}"
    python3 -m pip install --no-build-isolation --no-deps -e "${INFINILM_REPO_DIR}"
  else
    warn "INFINILM_REPO_DIR=${INFINILM_REPO_DIR} does not exist; skipping editable install."
  fi
else
  warn "Python package 'infinilm' is NOT importable."
  warn "Install it first (e.g. pip install -e /path/to/InfiniLM, or set INFINILM_REPO_DIR=/path/to/InfiniLM and re-run)."
fi

# --- 5. Readiness summary ---
echo
echo "================= InfiniCodeAgent Readiness ================="
echo "  Project dir : ${SCRIPT_DIR}"
echo "  Node        : $(node -v)"
echo "  npm         : $(npm -v 2>/dev/null || echo 'n/a')"
echo "  Build output: $([ -f "$SCRIPT_DIR/dist/src/runner.js" ] && echo 'present' || echo 'MISSING')"
echo "  infinilm py : $(python3 -c 'import infinilm; print("importable")' 2>/dev/null || echo 'NOT INSTALLED')"
echo "  Next steps  :"
echo "    1) bash start_model.sh --model /path/to/Qwen3.8-27B --background"
echo "    2) BASE_URL=http://127.0.0.1:8000/v1 bash scripts/check_infinilm.sh"
echo "    3) ./run_agent.sh --repo-path <dir> --task-file <file> --output-dir <dir>"
echo "============================================================="
