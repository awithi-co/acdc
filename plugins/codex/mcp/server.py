# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp==1.30.0", "websockets==15.0.1"]
# ///
"""ACDC MCP tools; each call is answered by this session's live broker."""

import argparse
import asyncio
from contextlib import suppress
import json
import os

from mcp import types
from mcp.server import Server
from mcp.server.models import InitializationOptions
from mcp.server.stdio import stdio_server
from platform_compat import on_termination
from lifecycle import record_interpreter
from version import VERSION
from relay import Relay, ensure_root
from session import (
    local_record,
    ensure_codex_discovery,
    register_codex_thread,
    project_key,
    current_cwd,
    relay_root,
    public_view,
    INSTRUCTIONS,
)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", required=True, choices=["claude", "codex"])
    args = parser.parse_args()
    root = relay_root()
    if args.agent == "claude":
        record_interpreter()
    thread_id = os.environ.get("CODEX_THREAD_ID") if args.agent == "codex" else None
    server = Server("acdc-relay")
    discover = args.agent == "codex" and os.environ.get("PLUGIN_ROOT")
    if discover:
        with suppress(OSError, ValueError):  # Each tool call retries and reports it.
            await ensure_codex_discovery()
    relay = Relay(root)

    async def own_broker():
        ensure_root(root)
        if discover:
            await ensure_codex_discovery()
        caller_id = thread_id
        if args.agent == "codex":
            meta = server.request_context.meta
            if meta is not None:
                caller_id = getattr(meta, "threadId", None) or caller_id
        record = local_record(root, args.agent, caller_id)
        if not record and args.agent == "codex" and caller_id:
            try:
                await register_codex_thread(caller_id)
            except ValueError:
                pass  # Reported below as an unregistered session.
            record = local_record(root, args.agent, caller_id)
        if record:
            try:
                return await relay.request(record["id"], {"op": "describe"}, timeout=1)
            except (ConnectionError, ValueError):
                pass
        return None

    def require(broker):
        if not broker:
            raise ValueError(
                "This session is not registered yet. Enable and trust ACDC hooks, run /reload-plugins and send a prompt."
                if args.agent == "claude"
                else "This Codex thread is not registered yet; send a prompt in it and retry. If it still fails, reload the plugin."
            )
        return broker["id"]

    tools = [
        types.Tool(
            name="list_peers",
            description="List open ACDC sessions with their titles, project and first-message preview.",
            inputSchema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        ),
        types.Tool(
            name="send_message",
            description="Post to this session's room. Every member reads it; to names who should answer (member IDs, or ['all']) and may be omitted with one other member. Acceptance is not proof of reading.",
            inputSchema={
                "type": "object",
                "properties": {
                    "to": {"type": "array", "items": {"type": "string"}},
                    "text": {"type": "string", "minLength": 1},
                },
                "required": ["text"],
                "additionalProperties": False,
            },
        ),
        types.Tool(
            name="connect_peer",
            description="Invite the session the user chose or named into this session's room, creating the room if needed, using its live ID from list_peers. Call once per session to add more.",
            inputSchema={
                "type": "object",
                "properties": {"to": {"type": "string"}},
                "required": ["to"],
                "additionalProperties": False,
            },
        ),
        types.Tool(
            name="disconnect_peer",
            description="Leave the room. A room left with one member closes.",
            inputSchema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        ),
        types.Tool(
            name="connection_status",
            description="Show the room's members, who started it, how many agent posts may still wake members, and, for context, the starting user's recent inputs read directly from their session.",
            inputSchema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        ),
        types.Tool(
            name="read_room",
            description="Read the room's messages after seq since (default: from the start), oldest first, one page at a time; next_since continues.",
            inputSchema={
                "type": "object",
                "properties": {"since": {"type": "integer", "minimum": 0}},
                "additionalProperties": False,
            },
        ),
    ]

    @server.list_tools()
    async def list_tools():
        with suppress(OSError, ValueError):  # Reported by the tools themselves.
            await own_broker()
        return tools

    @server.call_tool()
    async def call_tool(name, arguments):
        broker = await own_broker()
        if name == "list_peers":
            caller_cwd = (broker or {}).get("cwd") or current_cwd()
            caller_project = project_key(caller_cwd)
            result = [
                {**public_view(p), "same_project": p.get("project") == caller_project}
                for p in await relay.peers()
                if p["id"] != (broker or {}).get("id")
            ]
            result.sort(
                key=lambda p: (
                    not p["same_project"],
                    p["cwd"] != caller_cwd,
                    p["agent"],
                    p["name"],
                )
            )
        elif name == "connect_peer":
            result = await relay.request(
                require(broker), {"op": "connect", "to": arguments["to"]}
            )
            result["peer"] = public_view(result["peer"])
            result["self"] = public_view(result["self"])
        elif name == "disconnect_peer":
            result = await relay.request(require(broker), {"op": "disconnect"})
        elif name == "send_message":
            result = await relay.request(
                require(broker),
                {"op": "send", "to": arguments.get("to"), "text": arguments["text"]},
            )
        elif name == "connection_status":
            result = {
                "self": public_view(broker) if broker else None,
                "room": None,
                "user_request_evidence": {"requests": []},
            }
            if broker and broker.get("room"):
                try:
                    result.update(await relay.request(broker["id"], {"op": "status"}))
                except (ConnectionError, ValueError):
                    pass
        elif name == "read_room":
            result = await relay.request(
                require(broker), {"op": "read", "since": arguments.get("since", 0)}
            )
        else:
            raise ValueError("Unknown tool")
        return [
            types.TextContent(type="text", text=json.dumps(result, ensure_ascii=False))
        ]

    on_termination(asyncio.current_task().cancel)
    async with stdio_server() as (read, write):
        await server.run(
            read,
            write,
            InitializationOptions(
                server_name="acdc-relay",
                server_version=VERSION,
                capabilities=types.ServerCapabilities(tools=types.ToolsCapability()),
                instructions=INSTRUCTIONS,
            ),
        )


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
