import base64
import hashlib
import json
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from foxharness import __version__
from foxharness.mcp.config import USER_AGENT, ServerConfig

TIMEOUT = 20
SIGN_IN_SECONDS = 300
PROTOCOL_VERSION = "2025-06-18"
CALLBACK_PATH = "/callback"
PAGE = ("<!doctype html><title>Fox</title><body style='font-family:sans-serif;padding:3em'>"
        "<h2>{title}</h2><p>{text}</p>")
DONE_PAGE = PAGE.format(title="Fox is signed in.", text="You can close this tab and go back to Fox.")
FAILED_PAGE = PAGE.format(title="Fox couldn't sign in.", text="Go back to Fox to see what happened.")


class OAuthError(Exception):
    def __init__(self, message: str, error: str | None = None):
        super().__init__(message)
        self.error = error


@dataclass(frozen=True)
class AuthServer:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str | None = None


@dataclass(frozen=True)
class Protected:
    resource: str
    server: AuthServer
    scopes: tuple[str, ...] = ()


def challenge_params(header: str | None) -> dict[str, str]:
    return {key.lower(): quoted or bare
            for key, quoted, bare in re.findall(r'([A-Za-z_]+)=(?:"([^"]*)"|([^\s,]+))', header or "")}


def _origin(url: str) -> tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}", parts.path.rstrip("/")


def _well_known(url: str, name: str) -> list[str]:
    origin, path = _origin(url)
    return ([f"{origin}/.well-known/{name}{path}"] if path else []) + [f"{origin}/.well-known/{name}"]


def _get_json(url: str) -> dict | None:
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT,
                                                   "MCP-Protocol-Version": PROTOCOL_VERSION})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = json.load(response)
    except urllib.error.HTTPError as e:
        if e.code < 500:
            return None
        raise OAuthError(f"{url} answered HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise OAuthError(f"couldn't read {url}: {getattr(e, 'reason', e)}") from None
    return data if isinstance(data, dict) else None


def _refusal(url: str, error: urllib.error.HTTPError) -> OAuthError:
    try:
        body = json.loads(error.read() or b"{}")
    except (ValueError, OSError):
        body = {}
    code = body.get("error") if isinstance(body, dict) else None
    detail = body.get("error_description") if isinstance(body, dict) else None
    return OAuthError(f"{url} refused (HTTP {error.code}{', ' + code if code else ''})"
                      + (f": {detail}" if detail else ""), error=code)


def _post(url: str, body: bytes, headers: dict) -> dict:
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Accept": "application/json", "User-Agent": USER_AGENT, **headers})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            data = json.load(response)
    except urllib.error.HTTPError as e:
        raise _refusal(url, e) from None
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise OAuthError(f"couldn't reach {url}: {getattr(e, 'reason', e)}") from None
    if not isinstance(data, dict):
        raise OAuthError(f"{url} answered with something that isn't a JSON object")
    return data


def probe(config: ServerConfig) -> str:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
        "clientInfo": {"name": "fox", "version": __version__}}}).encode("utf-8")
    request = urllib.request.Request(config.url, data=body, method="POST", headers={
        "User-Agent": USER_AGENT, **config.headers, "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"})
    try:
        urllib.request.urlopen(request, timeout=TIMEOUT).close()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return e.headers.get("WWW-Authenticate") or ""
        raise OAuthError(f"{config.url} answered HTTP {e.code} instead of asking Fox to sign in") from None
    except (urllib.error.URLError, OSError) as e:
        raise OAuthError(f"couldn't reach {config.url}: {getattr(e, 'reason', e)}") from None
    raise OAuthError(f"{config.name} let Fox in without signing in, so there's nothing to sign in to")


def protected_resource(server_url: str, header: str | None) -> dict | None:
    hinted = challenge_params(header).get("resource_metadata")
    for url in ([hinted] if hinted else []) + _well_known(server_url, "oauth-protected-resource"):
        data = _get_json(url)
        if data and isinstance(data.get("authorization_servers"), list) and data["authorization_servers"]:
            return data
    return None


def authorization_server(issuer: str, legacy: bool = False) -> AuthServer:
    origin, path = _origin(issuer)
    if path:
        candidates = [f"{origin}/.well-known/oauth-authorization-server{path}",
                      f"{origin}/.well-known/openid-configuration{path}",
                      f"{issuer.rstrip('/')}/.well-known/openid-configuration"]
    else:
        candidates = [f"{origin}/.well-known/oauth-authorization-server", f"{origin}/.well-known/openid-configuration"]
    for url in candidates:
        data = _get_json(url)
        if not data or not data.get("authorization_endpoint") or not data.get("token_endpoint"):
            continue
        methods = data.get("code_challenge_methods_supported")
        if isinstance(methods, list) and "S256" not in methods:
            raise OAuthError(f"{issuer} doesn't support PKCE with S256, which Fox requires")
        return AuthServer(issuer=data.get("issuer") or issuer, authorization_endpoint=data["authorization_endpoint"],
                          token_endpoint=data["token_endpoint"],
                          registration_endpoint=data.get("registration_endpoint"))
    if legacy:
        return AuthServer(issuer=origin, authorization_endpoint=f"{origin}/authorize",
                          token_endpoint=f"{origin}/token", registration_endpoint=f"{origin}/register")
    raise OAuthError(f"couldn't find the sign-in details (OAuth metadata) of {issuer}")


def discover(server_url: str, header: str | None) -> Protected:
    metadata = protected_resource(server_url, header)
    hinted = challenge_params(header).get("scope")
    if metadata is None:
        origin, _ = _origin(server_url)
        return Protected(resource=server_url, server=authorization_server(origin, legacy=True),
                         scopes=tuple(hinted.split()) if hinted else ())
    supported = metadata.get("scopes_supported") if isinstance(metadata.get("scopes_supported"), list) else []
    resource = metadata.get("resource") if isinstance(metadata.get("resource"), str) else server_url
    return Protected(resource=resource, server=authorization_server(metadata["authorization_servers"][0]),
                     scopes=tuple(hinted.split()) if hinted else tuple(supported))


def register(server: AuthServer, redirect_uri: str) -> dict:
    if not server.registration_endpoint:
        raise OAuthError(f"{server.issuer} doesn't let apps register themselves. Register an app there by hand, "
                         "with the redirect URL http://127.0.0.1:<port>/callback, and put its client_id (and "
                         "callback_port) under \"oauth\" for this server in mcp.json")
    data = _post(server.registration_endpoint, json.dumps({
        "client_name": "Fox", "redirect_uris": [redirect_uri], "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"], "token_endpoint_auth_method": "none",
    }).encode("utf-8"), {"Content-Type": "application/json"})
    if not data.get("client_id"):
        raise OAuthError(f"{server.registration_endpoint} registered Fox without giving it a client_id")
    return {"client_id": data["client_id"], "client_secret": data.get("client_secret"),
            "token_endpoint_auth_method": data.get("token_endpoint_auth_method") or "none"}


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def authorize_url(server: AuthServer, client_id: str, redirect_uri: str, challenge: str, state: str,
                  scopes: tuple[str, ...], resource: str) -> str:
    query = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
             "code_challenge": challenge, "code_challenge_method": "S256", "state": state, "resource": resource}
    if scopes:
        query["scope"] = " ".join(scopes)
    joiner = "&" if "?" in server.authorization_endpoint else "?"
    return f"{server.authorization_endpoint}{joiner}{urllib.parse.urlencode(query)}"


def token_request(token_endpoint: str, client: dict, fields: dict) -> dict:
    fields = {**fields, "client_id": client["client_id"]}
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    secret = client.get("client_secret")
    if secret and client.get("token_endpoint_auth_method") == "client_secret_basic":
        pair = f"{urllib.parse.quote(client['client_id'], safe='')}:{urllib.parse.quote(secret, safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(pair.encode("utf-8")).decode("ascii")
        del fields["client_id"]
    elif secret:
        fields["client_secret"] = secret
    data = _post(token_endpoint, urllib.parse.urlencode(fields).encode("ascii"), headers)
    if not isinstance(data.get("access_token"), str) or not data["access_token"]:
        raise OAuthError(f"{token_endpoint} answered without an access token", error=data.get("error"))
    return data


def exchange(protected: Protected, client: dict, code: str, verifier: str, redirect_uri: str) -> dict:
    return token_request(protected.server.token_endpoint, client, {
        "grant_type": "authorization_code", "code": code, "code_verifier": verifier,
        "redirect_uri": redirect_uri, "resource": protected.resource})


def refresh(record: dict) -> dict:
    return token_request(record["token_endpoint"], record["client"], {
        "grant_type": "refresh_token", "refresh_token": record["refresh_token"], "resource": record["resource"]})


def _expiry(tokens: dict, now: float) -> float | None:
    try:
        return now + float(tokens["expires_in"])
    except (KeyError, TypeError, ValueError):
        return None


def to_record(protected: Protected, client: dict, tokens: dict) -> dict:
    now = time.time()
    return {"resource": protected.resource, "issuer": protected.server.issuer,
            "token_endpoint": protected.server.token_endpoint, "client": client,
            "access_token": tokens["access_token"], "refresh_token": tokens.get("refresh_token"),
            "expires_at": _expiry(tokens, now), "saved_at": now}


def refreshed(record: dict, tokens: dict) -> dict:
    now = time.time()
    return {**record, "access_token": tokens["access_token"],
            "refresh_token": tokens.get("refresh_token") or record.get("refresh_token"),
            "expires_at": _expiry(tokens, now), "saved_at": now}


class Callback:
    def __init__(self, port: int = 0):
        self.state = secrets.token_urlsafe(24)
        self.answer: dict[str, str] | None = None
        self.done = threading.Event()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                target = urllib.parse.urlsplit(self.path)
                if target.path != CALLBACK_PATH:
                    self.send_response(404)
                    self.end_headers()
                    return
                query = {k: v[0] for k, v in urllib.parse.parse_qs(target.query).items()}
                good = bool(query.get("code")) and query.get("state") == outer.state
                page = (DONE_PAGE if good else FAILED_PAGE).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                if not outer.done.is_set():
                    outer.answer = query
                    outer.done.set()

        try:
            self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        except OSError as e:
            raise OAuthError(f"couldn't listen for the browser on 127.0.0.1:{port}: {e}") from None
        self.redirect_uri = f"http://127.0.0.1:{self.server.server_address[1]}{CALLBACK_PATH}"
        threading.Thread(target=self.server.serve_forever, args=(0.1,), daemon=True,
                         name="mcp-oauth-callback").start()

    def wait(self, seconds: float) -> str:
        if not self.done.wait(seconds):
            raise OAuthError(f"no answer from the browser in {seconds / 60:g} minutes")
        answer = self.answer or {}
        if answer.get("error"):
            raise OAuthError(f"the sign-in was refused: {answer.get('error_description') or answer['error']}",
                             error=answer["error"])
        if answer.get("state") != self.state:
            raise OAuthError("the browser's answer doesn't belong to this sign-in (state mismatch); try again")
        if not answer.get("code"):
            raise OAuthError("the browser came back without a sign-in code")
        return answer["code"]

    def close(self) -> None:
        if not self.done.is_set():
            self.answer = {"error": "cancelled", "error_description": "it was cancelled"}
            self.done.set()
        self.server.shutdown()
        self.server.server_close()


class SignIn:
    def __init__(self, config: ServerConfig, seconds: float = SIGN_IN_SECONDS):
        self.seconds = seconds
        found = discover(config.url, probe(config))
        settings = config.oauth
        self.protected = Protected(resource=found.resource, server=found.server,
                                   scopes=settings.scopes or found.scopes)
        self.callback = Callback(settings.callback_port)
        try:
            if settings.client_id:
                self.client = {"client_id": settings.client_id, "client_secret": settings.client_secret,
                               "token_endpoint_auth_method": settings.auth_method}
            else:
                self.client = register(self.protected.server, self.callback.redirect_uri)
            self.verifier, challenge = pkce()
            self.url = authorize_url(self.protected.server, self.client["client_id"], self.callback.redirect_uri,
                                     challenge, self.callback.state, self.protected.scopes, self.protected.resource)
        except BaseException:
            self.callback.close()
            raise

    def finish(self) -> dict:
        code = self.callback.wait(self.seconds)
        tokens = exchange(self.protected, self.client, code, self.verifier, self.callback.redirect_uri)
        return to_record(self.protected, self.client, tokens)

    def close(self) -> None:
        self.callback.close()


def sign_in(config: ServerConfig, *, show=print, open_url=webbrowser.open,
            seconds: float = SIGN_IN_SECONDS) -> dict:
    flow = SignIn(config, seconds)
    try:
        show(flow.url)
        open_url(flow.url)
        return flow.finish()
    finally:
        flow.close()
