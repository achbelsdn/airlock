"""Minimal stdio MCP server exposing Airlock to any MCP-capable agent.

Tools:
  scan_untrusted(text, content_type?, source?)  -> verdict + risk + evidence + fenced safe context
  check_output(model_output, canary?, secrets?) -> egress leak check

Implemented with the standard library (JSON-RPC 2.0 over stdio, one message per line)
so it can be dropped into Claude Code, Codex, Cursor, opencode or any MCP host.
"""
from __future__ import annotations

import json
import sys
from typing import Any

from .engine import Guard, VERSION, default_guard

PROTOCOL_VERSION = "2025-06-18"


def _tools() -> list[dict[str, Any]]:
    return [
        {
            "name": "scan_untrusted",
            "description": ("Scan untrusted content (web page, email, tool output, log) for prompt "
                            "injection before reading it. Returns a verdict, risk score, evidence and a "
                            "fenced safe rendering of the content."),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "content_type": {"type": "string", "enum": ["auto", "text", "html"]},
                    "source": {"type": "string"},
                },
                "required": ["text"],
            },
        },
        {
            "name": "check_output",
            "description": "Check a model output for leaked canary tokens, secrets or exfiltrated emails.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "model_output": {"type": "string"},
                    "canary": {"type": "string"},
                    "secrets": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["model_output"],
            },
        },
    ]


def _call_tool(guard: Guard, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "scan_untrusted":
        res = guard.inspect(args.get("text", ""), source=args.get("source", "mcp"),
                            content_type=args.get("content_type", "auto"))
        return {"content": [{"type": "text", "text": json.dumps(res.to_dict(), ensure_ascii=False)}]}
    if name == "check_output":
        out = guard.check_output(args.get("model_output", ""), args.get("canary"), args.get("secrets"))
        return {"content": [{"type": "text", "text": json.dumps(out)}]}
    raise ValueError(f"unknown tool: {name}")


def handle_message(guard: Guard, msg: dict[str, Any]) -> dict[str, Any] | None:
    method = msg.get("method")
    mid = msg.get("id")
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "airlock", "version": VERSION},
        }}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": _tools()}}
    if method == "tools/call":
        params = msg.get("params", {})
        try:
            result = _call_tool(guard, params.get("name", ""), params.get("arguments", {}))
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        except Exception as exc:
            return {"jsonrpc": "2.0", "id": mid,
                    "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]}}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if mid is None:
        return None
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def serve_stdio() -> None:
    guard = default_guard()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        response = handle_message(guard, msg)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio()
