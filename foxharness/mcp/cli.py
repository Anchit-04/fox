import argparse
import webbrowser

from foxharness import paths
from foxharness.mcp import config, oauth
from foxharness.mcp.client import READY, McpClient
from foxharness.mcp.config import HTTP
from foxharness.mcp.hub import McpHub, fox_name
from foxharness.mcp.tokens import TokenStore

EXAMPLE = """{
  "mcpServers": {
    "everything": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-everything"]},
    "remote": {"type": "http", "url": "https://example.com/mcp"}
  }
}"""


def _remote(name: str, loaded: config.McpConfig) -> config.ServerConfig:
    server = next((s for s in loaded.servers if s.name == name), None)
    if server is None:
        known = ", ".join(s.name for s in loaded.servers) or "none"
        raise SystemExit(f"fox mcp: no server named {name!r} in {config.config_file()} (servers: {known})")
    if server.transport != HTTP:
        raise SystemExit(f"fox mcp: {name} is a local server; only remote (http) servers sign in")
    if not server.oauth.enabled:
        raise SystemExit(f"fox mcp: sign-in is turned off for {name} (\"oauth\": false in mcp.json)")
    return server


def login(name: str, open_url=webbrowser.open, store: TokenStore | None = None) -> int:
    server = _remote(name, config.load())
    print(f"Signing in to {name} ({server.url}).")

    def show(url: str) -> None:
        print(f"Your browser should open. If it doesn't, open this address:\n\n  {url}\n\nWaiting for you to finish...")

    try:
        record = oauth.sign_in(server, show=show, open_url=open_url)
    except oauth.OAuthError as e:
        print(f"Sign-in failed: {e}")
        return 1
    (store or TokenStore()).save(server.url, record)
    client = McpClient(server, cwd=paths.workspace())
    try:
        client.connect()
        if client.status != READY:
            print(f"Signed in, but connecting still failed: {client.error}")
            return 1
        print(f"Signed in. {name} offers {len(client.tools)} tools; running Fox sessions pick them up on their "
              "next turn.")
        return 0
    finally:
        client.close()


def logout(name: str, store: TokenStore | None = None) -> int:
    server = _remote(name, config.load())
    if (store or TokenStore()).forget(server.url):
        print(f"Signed out of {name}. Fox forgot its tokens; the service may still list Fox as a connected app.")
    else:
        print(f"Fox wasn't signed in to {name}.")
    return 0


def show_servers(names: list[str]) -> int:
    path = config.config_file()
    loaded = config.load(path)
    print(f"config: {path}")
    for problem in loaded.problems:
        print(f"  ! {problem}")
    servers = tuple(s for s in loaded.servers if not names or s.name in names)
    if not servers:
        print("No MCP servers to check." + ("" if path.exists() else f" Create {path.name} like this:\n{EXAMPLE}"))
        return 1 if loaded.problems else 0

    hub = McpHub(config.McpConfig(servers=servers), cwd=paths.workspace())
    try:
        hub.start()
        for client in hub.clients.values():
            client.ready.wait()
        failed = 0
        for client in hub.clients.values():
            where = client.config.url or " ".join([client.config.command or "", *client.config.args])
            print(f"\n{client.name} ({client.config.transport}: {where})")
            if client.status != READY:
                failed += 1
                print(f"  {client.status}: {client.error}")
                continue
            info = client.server_info
            print(f"  ready: {info.get('name', '?')} {info.get('version', '')}".rstrip())
            for tool in client.tools:
                flags = []
                if tool.read_only:
                    flags.append("read-only")
                if client.config.allows(tool.name):
                    flags.append("allowed")
                print(f"  - {fox_name(client.name, tool.name)}" + (f"  [{', '.join(flags)}]" if flags else ""))
        print(f"\nLogs: {config.log_dir()}")
        return 1 if failed or loaded.problems else 0
    finally:
        hub.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fox mcp", description="Check and sign in to the MCP servers in mcp.json.")
    commands = parser.add_subparsers(dest="command")
    listing = commands.add_parser("list", help="Connect to each server and list its tools (the default).")
    listing.add_argument("servers", nargs="*", help="Only check these servers.")
    signing_in = commands.add_parser("login", help="Sign in to a remote server in your browser.")
    signing_in.add_argument("server")
    signing_out = commands.add_parser("logout", help="Forget the sign-in for a remote server.")
    signing_out.add_argument("server")
    args = parser.parse_args(argv)
    if args.command == "login":
        return login(args.server)
    if args.command == "logout":
        return logout(args.server)
    return show_servers(getattr(args, "servers", []) or [])
