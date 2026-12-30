"""An isolated MCP client/server pair. The assistant never supplies Lua, paths or commands."""
import asyncio
import functools
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def checked(fn):
    @functools.wraps(fn)
    def run(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            return {'failed': type(exc).__name__, 'reason': str(exc)[:400]}
    return run


def serve():
    from mcp.server.mcpserver import MCPServer
    import transport
    server = MCPServer("AquaLens Resolve")

    @server.tool()
    @checked
    def connect(launch: bool = False) -> dict:
        """Connect only to the AquaLens workspace, optionally creating it on cold launch."""
        return transport.start_session(launch)

    @server.tool()
    @checked
    def assemble(version: str) -> dict:
        """Make one version from the current job's local, prepared clips."""
        from timeline import assemble as build
        return build(Path.cwd(), version)

    @server.tool()
    @checked
    def proofs(version: str) -> dict:
        """Export the predefined frames used for comparison."""
        from timeline import proofs as export
        return export(Path.cwd(), version)

    @server.tool()
    @checked
    def controls(version: str) -> dict:
        """Sample motion only for the clips being evaluated on this pass."""
        from timeline import proofs as export
        return export(Path.cwd(), version, motion=True)

    @server.tool()
    @checked
    def render(version: str) -> dict:
        """Start one named job, without touching unrelated jobs."""
        from timeline import render as start
        return start(Path.cwd(), version)

    @server.tool()
    @checked
    def status(version: str) -> dict:
        """Read back the state of this run's render job."""
        from timeline import status as inspect
        return inspect(Path.cwd(), version)

    @server.tool()
    @checked
    def archive() -> dict:
        """Save the generated project on this Mac."""
        from timeline import save
        return save(Path.cwd())

    @server.tool()
    @checked
    def release() -> dict:
        """Save our completed timeline and return only the matching idle editor process."""
        from timeline import release
        return release(Path.cwd())

    server.run()


async def client(requests):
    allowed = sys.argv[2] if len(sys.argv)==3 and sys.argv[1]=='--console' else ''
    params = StdioServerParameters(command=sys.executable,
        args=['-B','-I', str(Path(__file__).resolve()), '--serve'], cwd=str(Path.cwd()),
        env={'RESOLVE_PILOT_HOME': str(Path(sys.prefix)/'pilot'),
             'AQUALENS_CONSOLE_PID':allowed,
             'RESOLVE_PILOT_CONSOLE_WINDOW': 'keep'})
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = {tool.name for tool in (await session.list_tools()).tools}
            for command in requests:
                key = command['tool']
                if key not in tools:
                    raise ValueError('Unknown action')
                reply = await session.call_tool(key, command.get('args', {}))
                if reply.is_error:
                    print(json.dumps({'error': reply.content[0].text[:450]}), flush=True)
                    return 1
                data = json.loads(reply.content[0].text)
                print(json.dumps({'tool': key, 'data': data}), flush=True)
                if data.get('failed'):
                    return 1
                if key == 'render' and command.get('wait'):
                    last = -1
                    deadline = asyncio.get_running_loop().time()+1800
                    while asyncio.get_running_loop().time() < deadline:
                        await asyncio.sleep(2)
                        result = await session.call_tool('status', command['args'])
                        if result.is_error:
                            print(json.dumps({'error':'Render status unavailable'}),flush=True)
                            return 1
                        state = json.loads(result.content[0].text)
                        status = state.get('JobStatus')
                        percent = state.get('CompletionPercentage', 0)
                        if status == 'Complete' or percent >= last+10 or state.get('failed'):
                            print(json.dumps({'tool':'status', 'data':state}), flush=True)
                            last = percent
                        if status == 'Complete':
                            break
                        if status not in ('Ready', 'Rendering', 'Queued', 'In Progress'):
                            print(json.dumps({'error':str(state)[:450]}),flush=True)
                            return 1
                    else:
                        print(json.dumps({'error':'Render timed out'}),flush=True)
                        return 1
    return 0


if __name__ == '__main__':
    if sys.argv[1:] == ['--serve']:
        serve()
    else:
        sys.exit(asyncio.run(client(json.load(sys.stdin))))
