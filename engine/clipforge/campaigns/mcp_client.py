"""Cliente MCP (HTTP "streamable") con OAuth 2.1 para el servidor oficial de Clipeamos.

Clipeamos ofrece un MCP de solo lectura (campañas + brief, clips, ganancias). Se conecta
como cualquier cliente MCP estándar:
 1. Descubre el servidor de autorización (RFC 9728 / RFC 8414).
 2. Se registra como cliente público (RFC 7591), sin secreto.
 3. Inicio de sesión en la web de Clipeamos con PKCE S256 y state de un solo uso.
 4. Tokens cifrados en la bóveda; se renuevan solos con el refresh token.
No escribe nada en Clipeamos: solo llama herramientas de lectura.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx

from ..audit import record
from ..state import AppState
from ..storage.secrets_repo import get_secret, put_secret

PROTOCOL_VERSION = "2025-06-18"
OWNER = "app:clipeamos"
STATE_TTL = 600


class McpError(RuntimeError):
    pass


@dataclass
class _Pending:
    verifier: str
    redirect_uri: str
    created: float


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def parse_sse(text: str) -> list[dict]:
    """Respuesta MCP en formato text/event-stream → lista de mensajes JSON-RPC."""
    out, data = [], []
    for line in text.splitlines():
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif not line.strip() and data:
            out.append(json.loads("\n".join(data)))
            data = []
    if data:
        out.append(json.loads("\n".join(data)))
    return out


class McpConnector:
    def __init__(self, state: AppState, server_url: str, http: httpx.AsyncClient | None = None) -> None:
        self.state = state
        self.server_url = server_url.rstrip("/")
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(20, read=60))
        self._pending: dict[str, _Pending] = {}
        self._session: str | None = None
        self._rpc_id = 0

    # ---------- secretos ----------
    def _get(self, kind: str) -> str | None:
        with self.state.sessions() as db:
            return get_secret(db, self.state.vault, OWNER, kind)

    def _put(self, **values: str) -> None:
        with self.state.sessions.begin() as db:
            for kind, value in values.items():
                put_secret(db, self.state.vault, OWNER, kind, value)

    def connected(self) -> bool:
        return bool(self._get("refresh_token") or self._get("access_token"))

    # ---------- descubrimiento ----------
    async def discover(self) -> dict:
        cached = self._get("as_metadata")
        if cached:
            return json.loads(cached)
        parsed = urlparse(self.server_url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        resource_meta = None
        resp = await self.http.post(self.server_url, json={"jsonrpc": "2.0", "id": 0, "method": "ping"},
                                    headers={"Accept": "application/json, text/event-stream"})
        match = re.search(r'resource_metadata="([^"]+)"', resp.headers.get("www-authenticate", ""))
        candidates = [match.group(1)] if match else []
        candidates += [f"{origin}/.well-known/oauth-protected-resource{parsed.path}",
                       f"{origin}/.well-known/oauth-protected-resource"]
        for url in candidates:
            if urlparse(url).scheme != "https" and not url.startswith("http://127.0.0.1"):
                continue
            r = await self.http.get(url)
            if r.status_code == 200:
                resource_meta = r.json()
                break
        issuer = (resource_meta or {}).get("authorization_servers", [origin])[0]
        ip = urlparse(issuer)
        meta = None
        for url in (f"{ip.scheme}://{ip.netloc}/.well-known/oauth-authorization-server{ip.path.rstrip('/')}",
                    f"{ip.scheme}://{ip.netloc}/.well-known/openid-configuration{ip.path.rstrip('/')}",
                    f"{ip.scheme}://{ip.netloc}/.well-known/oauth-authorization-server"):
            r = await self.http.get(url)
            if r.status_code == 200:
                meta = r.json()
                break
        if not meta or "authorization_endpoint" not in meta or "token_endpoint" not in meta:
            raise McpError("No se encontró el servidor de inicio de sesión de Clipeamos")
        if "S256" not in meta.get("code_challenge_methods_supported", ["S256"]):
            raise McpError("El servidor no admite PKCE S256")
        meta["_scopes"] = (resource_meta or {}).get("scopes_supported") or meta.get("scopes_supported") or []
        self._put(as_metadata=json.dumps(meta))
        return meta

    async def _client_id(self, meta: dict, redirect_uri: str) -> str:
        cid = self._get("client_id")
        if cid:
            return cid
        reg = meta.get("registration_endpoint")
        if not reg:
            raise McpError("Clipeamos no permite registrar la app automáticamente")
        r = await self.http.post(reg, json={
            "client_name": "ClipForge (Fenrir)", "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
            "token_endpoint_auth_method": "none"})
        if r.status_code not in (200, 201):
            raise McpError(f"Registro de la app rechazado ({r.status_code})")
        cid = r.json()["client_id"]
        self._put(client_id=cid)
        return cid

    # ---------- inicio de sesión ----------
    async def start(self, redirect_uri: str) -> str:
        meta = await self.discover()
        cid = await self._client_id(meta, redirect_uri)
        now = time.time()
        self._pending = {k: p for k, p in self._pending.items() if now - p.created < STATE_TTL}
        verifier = _b64(secrets.token_bytes(48))
        state = _b64(secrets.token_bytes(24))
        self._pending[state] = _Pending(verifier, redirect_uri, now)
        params = {"response_type": "code", "client_id": cid, "redirect_uri": redirect_uri, "state": state,
                  "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
                  "code_challenge_method": "S256", "resource": self.server_url}
        if meta.get("_scopes"):
            params["scope"] = " ".join(meta["_scopes"])
        return f"{meta['authorization_endpoint']}?{urlencode(params)}"

    async def finish(self, state: str, code: str) -> None:
        pending = self._pending.pop(state, None)
        if pending is None or time.time() - pending.created > STATE_TTL:
            raise McpError("El inicio de sesión caducó o no es válido; vuelve a intentarlo")
        meta = await self.discover()
        r = await self.http.post(meta["token_endpoint"], data={
            "grant_type": "authorization_code", "code": code, "redirect_uri": pending.redirect_uri,
            "client_id": self._get("client_id"), "code_verifier": pending.verifier, "resource": self.server_url})
        if r.status_code != 200:
            raise McpError(f"Clipeamos rechazó el código ({r.status_code})")
        self._store_tokens(r.json())
        with self.state.sessions.begin() as db:
            record(db, "admin", "campaigns.clipeamos_connected")

    def _store_tokens(self, tok: dict) -> None:
        values = {"access_token": tok["access_token"],
                  "expires_at": str(int(time.time()) + int(tok.get("expires_in", 3600)) - 60)}
        if tok.get("refresh_token"):
            values["refresh_token"] = tok["refresh_token"]
        self._put(**values)

    async def _access_token(self, force_refresh: bool = False) -> str:
        token, exp = self._get("access_token"), int(self._get("expires_at") or 0)
        if token and not force_refresh and time.time() < exp:
            return token
        refresh = self._get("refresh_token")
        if not refresh:
            raise McpError("Clipeamos no está conectado")
        meta = await self.discover()
        r = await self.http.post(meta["token_endpoint"], data={
            "grant_type": "refresh_token", "refresh_token": refresh, "client_id": self._get("client_id"),
            "resource": self.server_url})
        if r.status_code != 200:
            raise McpError("La sesión de Clipeamos caducó; vuelve a conectarla")
        self._store_tokens(r.json())
        return self._get("access_token") or ""

    # ---------- JSON-RPC ----------
    async def _rpc(self, method: str, params: dict | None = None, *, notify: bool = False,
                   retry: bool = True) -> Any:
        token = await self._access_token()
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
                   "MCP-Protocol-Version": PROTOCOL_VERSION}
        if self._session:
            headers["Mcp-Session-Id"] = self._session
        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            body["params"] = params
        if not notify:
            self._rpc_id += 1
            body["id"] = self._rpc_id
        r = await self.http.post(self.server_url, json=body, headers=headers)
        if r.status_code == 401 and retry:
            await self._access_token(force_refresh=True)
            return await self._rpc(method, params, notify=notify, retry=False)
        if r.status_code == 404 and self._session and retry:  # sesión MCP caducada
            self._session = None
            await self.initialize()
            return await self._rpc(method, params, notify=notify, retry=False)
        if r.status_code >= 400:
            raise McpError(f"Clipeamos respondió {r.status_code}")
        if "mcp-session-id" in r.headers:
            self._session = r.headers["mcp-session-id"]
        if notify or r.status_code == 202:
            return None
        msgs = parse_sse(r.text) if r.headers.get("content-type", "").startswith("text/event-stream") else [r.json()]
        for msg in msgs:
            if msg.get("id") == body.get("id"):
                if "error" in msg:
                    raise McpError(str(msg["error"].get("message", "error MCP"))[:200])
                return msg.get("result")
        raise McpError("Respuesta MCP sin resultado")

    async def initialize(self) -> dict:
        self._session = None
        result = await self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "ClipForge", "version": "0.3"}})
        await self._rpc("notifications/initialized", notify=True)
        return result or {}

    async def list_tools(self) -> list[dict]:
        if not self._session:
            await self.initialize()
        tools, cursor = [], None
        for _ in range(10):
            res = await self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            tools += res.get("tools", [])
            cursor = res.get("nextCursor")
            if not cursor:
                break
        return tools

    async def call(self, name: str, arguments: dict | None = None) -> Any:
        if not self._session:
            await self.initialize()
        res = await self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        if res.get("isError"):
            raise McpError(f"La herramienta {name} falló")
        if res.get("structuredContent") is not None:
            return res["structuredContent"]
        texts = [c.get("text", "") for c in res.get("content", []) if c.get("type") == "text"]
        joined = "\n".join(texts)
        try:
            return json.loads(joined)
        except ValueError:
            return joined
