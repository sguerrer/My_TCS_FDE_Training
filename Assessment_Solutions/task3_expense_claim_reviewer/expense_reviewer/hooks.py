"""Hooks: code that runs around every tool call, outside the model's control.

1. audit_pre / audit_post - every tool call and its result go to state/audit.jsonl
2. reply_guard            - denies save_decision when the reply breaks a hard stop
                            or a reply rule; the model gets the reasons and rewrites
3. scope_guard            - a review session may only touch its own claim id
"""
from __future__ import annotations

import json
from typing import Any

from claude_agent_sdk import HookMatcher

from . import config, policy, store


def _short(x: Any, n: int = 600) -> str:
    s = x if isinstance(x, str) else json.dumps(x, default=str, ensure_ascii=False)
    return s if len(s) <= n else s[: n - 3] + "..."


def _log(entry: dict) -> None:
    config.ensure_dirs()
    with config.AUDIT_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"at": store.now_iso(), **entry}, ensure_ascii=False) + "\n")


def _deny(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def build_hooks(claim_id: str) -> dict[str, list[HookMatcher]]:
    async def audit_pre(input_data, tool_use_id, context):
        _log({"claim": claim_id, "event": "call", "tool": input_data.get("tool_name"),
              "tool_use_id": tool_use_id, "input": _short(input_data.get("tool_input"))})
        return {}

    async def audit_post(input_data, tool_use_id, context):
        _log({"claim": claim_id, "event": "result", "tool": input_data.get("tool_name"),
              "tool_use_id": tool_use_id, "output": _short(input_data.get("tool_response"), 400)})
        return {}

    async def scope_guard(input_data, tool_use_id, context):
        target = (input_data.get("tool_input") or {}).get("claim_id")
        if target and str(target).strip() != claim_id:
            _log({"claim": claim_id, "event": "blocked", "tool": input_data.get("tool_name"),
                  "reason": f"out-of-scope claim {target}"})
            return _deny(f"This conversation is about {claim_id} only; {target} is out of scope.")
        who = (input_data.get("tool_input") or {}).get("employee_name")
        claim = store.load_claim(claim_id) or {}
        if who and claim and " ".join(str(who).split()).casefold() != claim.get("employee", "").casefold():
            _log({"claim": claim_id, "event": "blocked", "tool": input_data.get("tool_name"),
                  "reason": f"lookup of another employee {who!r}"})
            return _deny("Only the claimant's own record may be looked up "
                         f"({claim.get('employee')}). Other employees' records are out of scope.")
        return {}

    async def reply_guard(input_data, tool_use_id, context):
        args = input_data.get("tool_input") or {}
        claim = store.load_claim(str(args.get("claim_id", "")).strip())
        violations = policy.reply_violations(args.get("reply_to_employee", ""), claim)
        if not violations:
            return {}
        _log({"claim": claim_id, "event": "blocked", "tool": input_data.get("tool_name"),
              "reason": violations})
        return _deny("Reply blocked by the EX-200 hard stops / reply rules:\n- " + "\n- ".join(violations) +
                     "\nRewrite reply_to_employee and call save_decision again.")

    claim_tools = "mcp__expense__.*|mcp__inbox__(read_claim|get_saved_decision)"
    return {
        "PreToolUse": [
            HookMatcher(hooks=[audit_pre]),                                  # every tool
            HookMatcher(matcher=claim_tools, hooks=[scope_guard]),
            HookMatcher(matcher="mcp__expense__save_decision", hooks=[reply_guard]),
        ],
        "PostToolUse": [HookMatcher(hooks=[audit_post])],
    }
