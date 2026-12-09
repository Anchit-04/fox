import asyncio
import base64
import hashlib
import json
import secrets
import urllib.error
import urllib.parse
import urllib.request

AUTH_URL = "https://openrouter.ai/auth"
EXCHANGE_URL = "https://openrouter.ai/api/v1/auth/keys"
WAIT_SECONDS = 300
DONE_PAGE = ("<!doctype html><title>Fox</title><body style='font-family:sans-serif;padding:3em'>"
             "<h2>Fox has your OpenRouter key.</h2><p>You can close this tab and go back to Fox.</p>")


class SignInError(Exception):
    pass


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


class SignIn:
    def __init__(self):
        self.verifier = secrets.token_urlsafe(64)
        self.path = f"/callback/{secrets.token_urlsafe(16)}"
        self.code: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self.servers: list[asyncio.Server] = []
        self.url = ""

    async def open(self) -> str:
        first = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        port = first.sockets[0].getsockname()[1]
        self.servers.append(first)
        try:
            self.servers.append(await asyncio.start_server(self._handle, "::1", port))
        except OSError:
            pass
        query = urllib.parse.urlencode({"callback_url": f"http://localhost:{port}{self.path}",
                                        "code_challenge": _challenge(self.verifier),
                                        "code_challenge_method": "S256"})
        self.url = f"{AUTH_URL}?{query}"
        return self.url

    async def wait(self, seconds: float = WAIT_SECONDS) -> str:
        try:
            return await asyncio.wait_for(asyncio.shield(self.code), seconds)
        except asyncio.TimeoutError:
            raise SignInError(f"no answer from the browser in {seconds / 60:g} minutes") from None

    async def close(self) -> None:
        for server in self.servers:
            server.close()
            await server.wait_closed()
        if not self.code.done():
            self.code.cancel()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = (await asyncio.wait_for(reader.readline(), 10)).decode("latin-1")
            target = urllib.parse.urlsplit(line.split(" ")[1] if line.count(" ") >= 2 else "")
            code = urllib.parse.parse_qs(target.query).get("code", [""])[0]
            if target.path != self.path or not code:
                writer.write(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                return
            body = DONE_PAGE.encode()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\n"
                         b"Content-Length: " + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
            if not self.code.done():
                self.code.set_result(code)
        except (asyncio.TimeoutError, ConnectionError, UnicodeError):
            pass
        finally:
            try:
                await writer.drain()
                writer.close()
            except ConnectionError:
                pass


def exchange(code: str, verifier: str) -> str:
    body = json.dumps({"code": code, "code_verifier": verifier, "code_challenge_method": "S256"}).encode()
    request = urllib.request.Request(EXCHANGE_URL, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            key = json.load(response).get("key")
    except urllib.error.HTTPError as e:
        raise SignInError(f"OpenRouter refused the sign-in ({e.code})") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise SignInError(f"couldn't reach OpenRouter: {e}") from None
    if not key:
        raise SignInError("OpenRouter answered without a key")
    return key
