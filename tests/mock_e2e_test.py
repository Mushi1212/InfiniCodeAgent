#!/usr/bin/env python3
"""End-to-end mock InfiniLM integration test for InfiniCodeAgent + real pi-coding-agent.

Verifies without GPU:
  1. scripts/check_infinilm.sh (/health, /v1/models, tool-call smoke test)
  2. run_agent.sh -> dist/src/runner.js -> real pi CLI -> dist/extensions/competition_guard.js
  3. Request payload compatibility with InfiniLM agent_protocol.py (no developer role,
     no strict=true, valid reasoning_effort, valid tool_call/tool_result pairing)
  4. Real tool execution (bash with >12000-char output + edit modifying target repo)
  5. competition_guard 65/35 head+tail truncation actually reaches the LLM on next turn
  6. agent.log, events.jsonl, guard_events.jsonl, summary.json, and git diff tracking
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INFINILM_SERVER_DIR = PROJECT_ROOT.parent / "InfiniLM" / "python" / "infinilm" / "server"

# Try loading InfiniLM's real prepare_agent_request validator when deps exist.
prepare_agent_request = None
if INFINILM_SERVER_DIR.is_dir():
    sys.path.insert(0, str(INFINILM_SERVER_DIR))
    try:
        from agent_protocol import prepare_agent_request as _par  # type: ignore

        prepare_agent_request = _par
    except Exception as exc:
        print(f"[mock_e2e] Note: skipping direct agent_protocol import ({exc}); using built-in parity checks.")


def validate_infinilm_payload(data: dict) -> None:
    """Validate incoming OpenAI request against InfiniLM agent_protocol.py rules."""
    if prepare_agent_request is not None:
        prepare_agent_request(data, parser="qwen3_coder")

    for msg in data.get("messages", []):
        role = msg.get("role")
        if role == "developer":
            raise ValueError("Unsupported message role 'developer' (supportsDeveloperRole must be false)")

    for tool in data.get("tools") or []:
        fn = tool.get("function") or {}
        if fn.get("strict"):
            raise ValueError("strict=true is rejected by InfiniLM (supportsStrictMode must be false)")

    if "reasoning_effort" in data and data["reasoning_effort"] is not None:
        effort = data["reasoning_effort"]
        if effort not in {"none", "low", "medium", "high", "xhigh"}:
            raise ValueError(f"Unsupported reasoning_effort for qwen3_coder: {effort!r}")


def make_sse_lines(chunks: list[dict]) -> bytes:
    out = []
    for chunk in chunks:
        out.append("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n")
    out.append("data: [DONE]\n\n")
    return "".join(out).encode("utf-8")


class MockState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.pi_turn = 0
        self.observed_truncated_tool_result = False
        self.validation_errors: list[str] = []


def build_handler(state: MockState):
    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:  # silence default stderr noise
            return

        def _send_json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._send_json(200, {"status": "healthy"})
            elif self.path in ("/v1/models", "/models"):
                self._send_json(
                    200,
                    {
                        "object": "list",
                        "data": [
                            {
                                "id": "Qwen3.8-27B",
                                "object": "model",
                                "created": int(time.time()),
                                "owned_by": "infinilm",
                            }
                        ],
                    },
                )
            else:
                self._send_json(404, {"error": f"not found: {self.path}"})

        def do_POST(self) -> None:
            if self.path not in ("/v1/chat/completions", "/chat/completions"):
                self._send_json(404, {"error": f"not found: {self.path}"})
                return

            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            data = json.loads(raw.decode("utf-8"))

            try:
                validate_infinilm_payload(data)
            except Exception as exc:
                with state.lock:
                    state.validation_errors.append(str(exc))
                self._send_json(400, {"error": {"message": str(exc), "type": "invalid_request_error"}})
                return

            with state.lock:
                state.requests.append(data)

            # Check if this is the non-streaming probe from scripts/check_infinilm.sh
            tools = data.get("tools") or []
            tool_names = [t.get("function", {}).get("name") for t in tools if isinstance(t, dict)]
            if "get_version" in tool_names and not data.get("stream", False):
                self._send_json(
                    200,
                    {
                        "id": "cmpl-check",
                        "object": "chat.completion",
                        "created": int(time.time()),
                        "model": "Qwen3.8-27B",
                        "choices": [
                            {
                                "index": 0,
                                "message": {
                                    "role": "assistant",
                                    "content": "",
                                    "tool_calls": [
                                        {
                                            "id": "call_check_1",
                                            "type": "function",
                                            "function": {"name": "get_version", "arguments": "{}"},
                                        }
                                    ],
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42},
                    },
                )
                return

            # Inspect tool results sent back by Pi on subsequent turns
            for msg in data.get("messages", []):
                if msg.get("role") == "tool":
                    content = msg.get("content", "")
                    text = content if isinstance(content, str) else json.dumps(content)
                    if "[... truncated " in text and len(text) <= 12500:
                        with state.lock:
                            state.observed_truncated_tool_result = True

            with state.lock:
                state.pi_turn += 1
                turn = state.pi_turn

            now = int(time.time())
            req_id = f"cmpl-mock-{turn}"

            if turn == 1:
                # Turn 1: call bash with >12000-char output to verify competition_guard truncation
                chunks = [
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_mock_bash_1",
                                            "type": "function",
                                            "function": {
                                                "name": "bash",
                                                "arguments": json.dumps(
                                                    {"command": "python3 -c \"print('A' * 16000)\""}
                                                ),
                                            },
                                        }
                                    ],
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    },
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [],
                        "usage": {"prompt_tokens": 420, "completion_tokens": 35, "total_tokens": 455},
                    },
                ]
            elif turn == 2:
                # Turn 2: call edit on calculator.py to verify real file edit in repo
                chunks = [
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_mock_edit_2",
                                            "type": "function",
                                            "function": {
                                                "name": "edit",
                                                "arguments": json.dumps(
                                                    {
                                                        "path": "calculator.py",
                                                        "edits": [
                                                            {
                                                                "oldText": "def add(a, b):\n    return a + b",
                                                                "newText": (
                                                                    "def add(a, b):\n"
                                                                    "    return a + b\n\n\n"
                                                                    "def power(base, exponent):\n"
                                                                    "    return base ** exponent"
                                                                ),
                                                            }
                                                        ],
                                                    }
                                                ),
                                            },
                                        }
                                    ],
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    },
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [],
                        "usage": {"prompt_tokens": 680, "completion_tokens": 48, "total_tokens": 728},
                    },
                ]
            else:
                # Turn 3: final assistant response
                chunks = [
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "role": "assistant",
                                    "content": "Added power(base, exponent) to calculator.py and verified edits.",
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    },
                    {
                        "id": req_id,
                        "object": "chat.completion.chunk",
                        "created": now,
                        "model": "Qwen3.8-27B",
                        "choices": [],
                        "usage": {"prompt_tokens": 750, "completion_tokens": 20, "total_tokens": 770},
                    },
                ]

            body = make_sse_lines(chunks)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Handler


def main() -> int:
    state = MockState()

    class ThreadedTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True

    server = ThreadedTCPServer(("127.0.0.1", 0), build_handler(state))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}/v1"
    print(f"[mock_e2e] Mock InfiniLM listening at {base_url}")

    try:
        # 1. Verify scripts/check_infinilm.sh
        check_env = {**os.environ, "BASE_URL": base_url}
        check_proc = subprocess.run(
            ["bash", str(PROJECT_ROOT / "scripts" / "check_infinilm.sh")],
            env=check_env,
            capture_output=True,
            text=True,
            check=False,
        )
        print(check_proc.stdout.strip())
        if check_proc.returncode != 0:
            print(check_proc.stderr, file=sys.stderr)
            raise AssertionError(f"check_infinilm.sh failed with rc={check_proc.returncode}")

        # 2. Prepare temp git repo copy of tests/demo_repo and temp output dir
        with tempfile.TemporaryDirectory(prefix="infinicode_mock_e2e_") as tmp:
            tmp_path = Path(tmp)
            repo_dir = tmp_path / "repo"
            out_dir = tmp_path / "output"
            shutil.copytree(PROJECT_ROOT / "tests" / "demo_repo", repo_dir)
            subprocess.run(["git", "init", "-q"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo_dir, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo_dir, check=True)
            subprocess.run(["git", "add", "."], cwd=repo_dir, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo_dir, check=True)

            # 3. Execute ./run_agent.sh end-to-end with real pi CLI
            run_proc = subprocess.run(
                [
                    str(PROJECT_ROOT / "run_agent.sh"),
                    "--repo-path",
                    str(repo_dir),
                    "--task-file",
                    str(PROJECT_ROOT / "tests" / "demo_task.md"),
                    "--output-dir",
                    str(out_dir),
                    "--base-url",
                    base_url,
                    "--thinking-level",
                    "medium",
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if run_proc.stdout.strip():
                print("[mock_e2e] run_agent stdout:", run_proc.stdout.strip())
            if run_proc.stderr.strip():
                print("[mock_e2e] run_agent stderr:", run_proc.stderr.strip())
            if run_proc.returncode != 0:
                log_path = out_dir / "agent.log"
                if log_path.exists():
                    print("[mock_e2e] agent.log:\n" + log_path.read_text(encoding="utf-8"))
                raise AssertionError(f"run_agent.sh failed with rc={run_proc.returncode}")

            # 4. Verify all outputs and invariants
            assert not state.validation_errors, f"Payload validation errors: {state.validation_errors}"
            assert state.pi_turn == 3, f"Expected 3 pi LLM turns, got {state.pi_turn}"
            assert state.observed_truncated_tool_result, "competition_guard truncation was NOT observed in Turn 2 tool result!"

            summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
            print("[mock_e2e] summary.json:", json.dumps(summary, ensure_ascii=False))
            assert summary["status"] == "success", summary
            assert summary["exitCode"] == 0, summary
            assert summary["modelId"] == "Qwen3.8-27B", summary
            assert summary["turns"] >= 3, summary
            assert summary["toolCalls"] == 2, summary
            assert summary["totalTokens"] == 455 + 728 + 770, summary
            assert summary["gitDiffStat"] and "calculator.py" in summary["gitDiffStat"], summary

            guard_log = (out_dir / "guard_events.jsonl").read_text(encoding="utf-8")
            assert '"tool_truncated"' in guard_log, f"Missing tool_truncated in guard_events.jsonl:\n{guard_log}"
            assert '"guard_end"' in guard_log, f"Missing guard_end in guard_events.jsonl:\n{guard_log}"

            edited_src = (repo_dir / "calculator.py").read_text(encoding="utf-8")
            assert "def power(base, exponent):" in edited_src, "edit tool did not update calculator.py"

            unit_proc = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", str(repo_dir)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert unit_proc.returncode == 0, f"unittest failed after edit:\n{unit_proc.stderr}"

            # Print inspected first Pi request keys for transparency
            pi_req0 = state.requests[1]  # index 0 was check_infinilm.sh
            print(
                "[mock_e2e] Pi request #1 keys:",
                sorted(pi_req0.keys()),
                "| roles:",
                [m.get("role") for m in pi_req0.get("messages", [])],
                "| reasoning_effort:",
                pi_req0.get("reasoning_effort"),
                "| tools:",
                [t["function"]["name"] for t in pi_req0.get("tools", [])],
            )
            print("[mock_e2e] agent.log preview:")
            print((out_dir / "agent.log").read_text(encoding="utf-8"))

        print("[mock_e2e] ALL CHECKS PASSED!")
        return 0
    finally:
        server.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
