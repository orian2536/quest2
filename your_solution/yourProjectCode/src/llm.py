"""
Thin wrapper around the Claude Code CLI (headless / --print mode).

Uses the local `claude` login (Claude Code subscription) instead of a paid
API key: every agent call shells out to the already-authenticated `claude`
binary. No ANTHROPIC_API_KEY or any other API key is required to run this
project.
"""
import json
import os
import shutil
import subprocess
import tempfile

DEFAULT_MODEL = "sonnet"
MAX_BUDGET_USD = "0.5"


def _find_claude_exe():
    env_override = os.environ.get("CLAUDE_EXE")
    if env_override:
        return env_override
    on_path = shutil.which("claude")
    if on_path:
        return on_path
    vscode_ext = os.path.join(
        os.path.expanduser("~"), ".vscode", "extensions"
    )
    if os.path.isdir(vscode_ext):
        candidates = sorted(
            d for d in os.listdir(vscode_ext) if d.startswith("anthropic.claude-code-")
        )
        if candidates:
            exe = os.path.join(
                vscode_ext, candidates[-1], "resources", "native-binary", "claude.exe"
            )
            if os.path.exists(exe):
                return exe
    raise RuntimeError(
        "Could not find the claude CLI. Set CLAUDE_EXE to its full path."
    )


class AgentCallError(RuntimeError):
    pass


def call_agent(system_prompt, user_message, json_schema=None, model=DEFAULT_MODEL):
    """Calls Claude Code headless with a custom system prompt and returns
    (result_text, meta) where meta has cost/usage info for logging.

    The agent only ever reads the text we give it and returns JSON, so it
    gets zero built-in tools (`--tools ""` - a strict allow-list of
    nothing, immune to any tool added in a future CLI version, unlike an
    explicit deny-list) and runs with its cwd set to a fresh, empty
    temporary directory outside the repo - so even if something did try to
    read or write a file by relative path, there is nothing there to find."""
    cmd = [
        _find_claude_exe(),  # looked up per call, so tests can import this without the CLI
        "-p",
        user_message,
        "--system-prompt",
        system_prompt,
        "--output-format",
        "json",
        "--model",
        model,
        "--max-budget-usd",
        MAX_BUDGET_USD,
        "--tools",
        "",
    ]
    if json_schema is not None:
        cmd += ["--json-schema", json.dumps(json_schema, ensure_ascii=False)]

    with tempfile.TemporaryDirectory(prefix="trip-agent-") as empty_dir:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", timeout=180,
            cwd=empty_dir,
        )
    if proc.returncode != 0:
        raise AgentCallError(f"claude exited {proc.returncode}: {proc.stderr or proc.stdout}")
    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as ex:
        raise AgentCallError(f"could not parse CLI output as JSON: {ex}\n{proc.stdout}")
    if payload.get("is_error"):
        raise AgentCallError(f"agent call failed: {payload.get('result')}")

    meta = {
        "cost_usd": payload.get("total_cost_usd"),
        "usage": payload.get("usage"),
        "session_id": payload.get("session_id"),
    }
    return payload.get("result", ""), meta


def call_agent_json(system_prompt, user_message, json_schema=None, model=DEFAULT_MODEL):
    """Same as call_agent, but parses the result text as JSON."""
    text, meta = call_agent(system_prompt, user_message, json_schema=json_schema, model=model)
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        if text.endswith("```"):
            text = text.rsplit("```", 1)[0]
    try:
        return json.loads(text), meta
    except json.JSONDecodeError as ex:
        raise AgentCallError(f"agent did not return valid JSON: {ex}\n---\n{text}")
