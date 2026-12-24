"""Client for the TypeScript MCP ledger server."""

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Protocol

from mcp.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

from .tracing import tracer

ROOT = Path(__file__).resolve().parents[2]


class ToolRefused(Exception):
    """The server understood the request and said no. Retrying will not help."""


class ToolUnavailable(Exception):
    """No reply. The request may or may not have been carried out."""


class Ledger(Protocol):
    async def call(self, tool: str, arguments: dict) -> dict: ...


class McpLedger:
    def __init__(self, client: Client):
        self.client = client

    async def call(self, tool: str, arguments: dict) -> dict:
        with tracer.start_as_current_span(f"tool {tool}") as span:
            result = await self.client.call_tool(tool, arguments)
            span.set_attribute("tool.refused", bool(result.is_error))
            if result.is_error:
                raise ToolRefused(result.content[0].text)
            return result.structured_content


@asynccontextmanager
async def open_ledger(payments_file: Path):
    server = ROOT / "server" / "dist" / "index.js"
    if not server.exists():
        raise SystemExit("Build the server first: cd server && npm install && npm run build")
    params = StdioServerParameters(
        command="node",
        args=[str(server)],
        env={
            "PATH": os.environ["PATH"],
            "LEDGER_DATA": str(ROOT / "data"),
            "LEDGER_PAYMENTS": str(payments_file),
        },
    )
    async with Client(stdio_client(params)) as client:
        yield McpLedger(client)
