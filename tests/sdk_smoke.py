"""Optional check using the official MCP Python SDK (mcp 1.x), which is not needed at runtime."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SCRIPT = Path(__file__).resolve().parents[1] / "folder_link.py"


async def main():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve() / "project"
        root.mkdir()
        launcher = sys.argv[1] if len(sys.argv) > 1 else sys.executable
        flags = [] if len(sys.argv) > 1 else ["-I", "-S", str(SCRIPT)]
        params = StdioServerParameters(command=launcher, args=flags + ["--root", str(root), "--write"])
        async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as s:
            hello = await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            assert names == {"list_directory", "read_file", "create_file", "replace_file"}, names

            async def use(tool, **args):
                reply = await s.call_tool(tool, args)
                assert not reply.isError, reply
                return json.loads(reply.content[0].text)

            await use("create_file", path="notes.md", text="first")
            assert (await use("list_directory"))["entries"] == [{"type": "file", "path": "notes.md"}]
            first = await use("read_file", path="notes.md")
            assert first["text"] == "first"
            await use("replace_file", path="notes.md", text="second", expected_sha256=first["sha256"])
            assert (root / "notes.md").read_text() == "second"
            print(f"OK {hello.serverInfo.name} {hello.serverInfo.version} on MCP {hello.protocolVersion}")


if __name__ == "__main__":
    asyncio.run(main())
