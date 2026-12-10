import json
import os
import sys
import threading
import time

PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNgYGD4DwABBAEAwS2OUAAAAABJRU5ErkJggg=="
PAGE = 3

tools = [
    {"name": "echo", "description": "Echo text back.",
     "inputSchema": {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object",
                     "properties": {"text": {"type": "string"}}, "required": ["text"]},
     "annotations": {"readOnlyHint": True}},
    {"name": "picture", "description": "Return a one-pixel image.", "inputSchema": {"type": "object"}},
    {"name": "fail", "description": "Always fails.", "inputSchema": {"type": "object"}},
    {"name": "roots", "description": "Ask the client for its roots.", "inputSchema": {"type": "object"}},
    {"name": "slow", "description": "Sleep, then answer.",
     "inputSchema": {"type": "object", "properties": {"seconds": {"type": "number"}}}},
    {"name": "crash", "description": "Exit the server.", "inputSchema": {"type": "object"}},
    {"name": "grow", "description": "Add a tool.", "inputSchema": {"type": "object"}},
]
write_lock = threading.Lock()
waiting: dict = {}
next_id = [1000]


def send(message: dict) -> None:
    with write_lock:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def ask_client(method: str) -> dict:
    next_id[0] += 1
    request_id = next_id[0]
    event = threading.Event()
    waiting[request_id] = [event, None]
    send({"jsonrpc": "2.0", "id": request_id, "method": method})
    event.wait(10)
    return waiting.pop(request_id)[1]


def text(value: str) -> dict:
    return {"content": [{"type": "text", "text": value}]}


def call(name: str, args: dict) -> dict:
    if name == "echo":
        return text(os.environ.get("FAKE_PREFIX", "") + args.get("text", ""))
    if name == "picture":
        return {"content": [{"type": "text", "text": "a pixel"},
                            {"type": "image", "mimeType": "image/png", "data": PIXEL}]}
    if name == "fail":
        return {"content": [{"type": "text", "text": "it broke"}], "isError": True}
    if name == "roots":
        return text(json.dumps(ask_client("roots/list")))
    if name == "slow":
        time.sleep(args.get("seconds", 1))
        return text("finally")
    if name == "crash":
        os._exit(3)
    if name == "grow":
        tools.append({"name": "extra", "description": "Added later.", "inputSchema": {"type": "object"}})
        send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        return text("grown")
    raise KeyError(name)


def handle(message: dict) -> None:
    method, request_id, params = message["method"], message.get("id"), message.get("params") or {}
    if method == "initialize":
        result = {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {"listChanged": True}},
                  "serverInfo": {"name": "fake", "version": "1.0"}, "instructions": "Be nice."}
    elif method == "tools/list":
        start = int(params.get("cursor") or 0)
        result = {"tools": tools[start:start + PAGE]}
        if start + PAGE < len(tools):
            result["nextCursor"] = str(start + PAGE)
    elif method == "tools/call":
        try:
            result = call(params["name"], params.get("arguments") or {})
        except KeyError:
            send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "no such tool"}})
            return
    elif request_id is None:
        return
    else:
        send({"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": "unknown method"}})
        return
    send({"jsonrpc": "2.0", "id": request_id, "result": result})


def main() -> None:
    sys.stderr.write("fake server starting\n")
    sys.stderr.flush()
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        if "method" not in message:
            slot = waiting.get(message.get("id"))
            if slot is not None:
                slot[1] = message.get("result")
                slot[0].set()
            continue
        threading.Thread(target=handle, args=(message,), daemon=True).start()


if __name__ == "__main__":
    main()
