"""Read-only stdio smoke test. Optional --media tests the first available Auto Edit timeline."""

import asyncio
import json
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run():
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(Path(__file__).with_name("server.py").resolve())],
    )
    async with stdio_client(params) as streams, ClientSession(*streams) as client:
        await client.initialize()
        tools = (await client.list_tools()).tools
        print(len(tools), [t.name for t in tools])
        assert len(tools) == 11

        async def call(tool, **kw):
            result = await client.call_tool(tool, kw)
            if result.isError:
                raise RuntimeError(result.content[0].text)
            if result.content[0].type == "image":
                print("JPEG base64 size", len(result.content[0].data))
                assert result.content[0].mimeType == "image/jpeg"
                return
            return result.structuredContent or json.loads(result.content[0].text)

        print(await call("studio_status"))
        data = await call("list_projects")
        projects = data["result"] if isinstance(data, dict) else data
        print(len(projects), "saved projects")
        if "--media" not in sys.argv:
            return
        auto = next(p for p in projects if p.get("auto_edit"))
        pid = auto["project_id"]
        overview = await call("timeline_overview", project_id=pid)
        video = next(c for c in overview["clips"] if c["track"] == 0)
        song = next(c for c in overview["clips"] if c["track"] == 2)
        args = {"project_id": pid, "clip_id": video["clip_id"]}
        print((await call("media_info", **args))["video"])
        await call("preview_frame", **args)
        beats = await call("analyze_music", music_path=song["path"])
        plan = await call(
            "plan_reel", project_id=pid, name="Studio MCP Test", music_path=song["path"]
        )
        assert plan["frames"] == beats["frames"][-1]
        print(
            "Plan",
            plan["aspect"],
            plan["frames"],
            "frames",
            len(plan["cuts"]),
            "cuts",
            plan["deep_track_files"],
            "tracks",
        )


if __name__ == "__main__":
    asyncio.run(run())
