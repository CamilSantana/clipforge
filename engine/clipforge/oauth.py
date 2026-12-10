"""Conexión de cuentas con OAuth 2.0 (código de autorización + PKCE).

- YouTube: cliente OAuth de "app de escritorio" de Google; redirección a 127.0.0.1.
- Instagram: "API de Instagram con inicio de sesión unificado" (apps nuevas de Meta).
  Diálogo de Facebook con config_id; se eligen cuentas de Instagram (sin Página) y
  Meta entrega un token de usuario del sistema que no caduca.

Nunca pedimos contraseñas: el usuario inicia sesión en la web oficial y nosotros
solo recibimos tokens, que se guardan cifrados con la bóveda.
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

import httpx
from sqlalchemy import select

from .audit import record
from .state import AppState
from .storage.models import Account
from .storage.secrets_repo import get_secret, put_secret

GRAPH_VERSION = "v26.0"
STATE_TTL = 600  # 10 minutos para completar el inicio de sesión


@dataclass(frozen=True)
class Provider:
    name: str
    platform: str
    auth_url: str
    token_url: str
    scopes: tuple[str, ...]
    extra_auth: dict[str, str] = field(default_factory=dict)


PROVIDERS: dict[str, Provider] = {
    "youtube": Provider(
        name="youtube",
        platform="youtube",
        auth_url="https://accounts.google.com/o/oauth2/v2/auth",
        token_url="https://oauth2.googleapis.com/token",
        scopes=(
            "https://www.googleapis.com/auth/youtube.upload",
            "https://www.googleapis.com/auth/youtube.readonly",
            "https://www.googleapis.com/auth/yt-analytics.readonly",
        ),
        extra_auth={"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"},
    ),
    "instagram": Provider(
        name="instagram",
        platform="instagram",
        auth_url=f"https://www.facebook.com/{GRAPH_VERSION}/dialog/oauth",
        token_url=f"https://graph.facebook.com/{GRAPH_VERSION}/oauth/access_token",
        scopes=("instagram_basic", "instagram_content_publish"),  # los manda la configuración
        extra_auth={"override_default_response_type": "true"},
    ),
}


class OAuthError(RuntimeError):
    pass


@dataclass
class _Pending:
    provider: str
    verifier: str
    redirect_uri: str
    created: float


class OAuthManager:
    def __init__(self, state: AppState, http: httpx.AsyncClient | None = None) -> None:
        self.state = state
        self.http = http or httpx.AsyncClient(timeout=30)
        self._pending: dict[str, _Pending] = {}

    # --- credenciales de la app (client id / secret) -------------------------
    def set_client(self, provider: str, client_id: str, client_secret: str, config_id: str = "") -> None:
        """Guarda las credenciales. Sin secreto nuevo se conserva el guardado (solo si existe)."""
        self._provider(provider)
        with self.state.sessions.begin() as db:
            if not client_secret and not get_secret(db, self.state.vault, f"app:{provider}", "client_secret"):
                raise OAuthError("Falta la clave secreta de la app")
            put_secret(db, self.state.vault, f"app:{provider}", "client_id", client_id)
            if client_secret:
                put_secret(db, self.state.vault, f"app:{provider}", "client_secret", client_secret)
            if config_id:
                put_secret(db, self.state.vault, f"app:{provider}", "config_id", config_id)
            record(db, "admin", "oauth.client_set", provider=provider, config=bool(config_id))

    def _config_id(self, provider: str) -> str:
        """Configuración de "Inicio de sesión con Facebook para empresas" (Meta)."""
        with self.state.sessions() as db:
            return get_secret(db, self.state.vault, f"app:{provider}", "config_id") or ""

    def _client(self, provider: str) -> tuple[str, str]:
        with self.state.sessions() as db:
            cid = get_secret(db, self.state.vault, f"app:{provider}", "client_id")
            sec = get_secret(db, self.state.vault, f"app:{provider}", "client_secret")
        if not cid or not sec:
            raise OAuthError(f"Falta configurar la app de {provider} (client id y secret)")
        return cid, sec

    def configured(self, provider: str) -> bool:
        try:
            self._client(provider)
            return True
        except OAuthError:
            return False

    @staticmethod
    def _provider(name: str) -> Provider:
        if name not in PROVIDERS:
            raise OAuthError("Proveedor desconocido")
        return PROVIDERS[name]

    # --- paso 1: URL de inicio de sesión ------------------------------------
    def start(self, provider: str, redirect_uri: str) -> str:
        prov = self._provider(provider)
        client_id, _ = self._client(provider)
        self._gc()
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self._pending[state] = _Pending(provider, verifier, redirect_uri, time.monotonic())
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": (" " if provider == "youtube" else ",").join(prov.scopes),
            "state": state,
            **prov.extra_auth,
        }
        if provider == "youtube":
            params["code_challenge"] = challenge
            params["code_challenge_method"] = "S256"
        else:
            config_id = self._config_id(provider)
            if not config_id:
                raise OAuthError("Falta el identificador de configuración de Meta")
            # Inicio de sesión unificado: los permisos y activos van en la configuración.
            params.pop("scope")
            params["config_id"] = config_id
        return f"{prov.auth_url}?{urlencode(params)}"

    def _gc(self) -> None:
        now = time.monotonic()
        for key in [k for k, p in self._pending.items() if now - p.created > STATE_TTL]:
            del self._pending[key]

    # --- paso 2: vuelta del navegador ---------------------------------------
    async def finish(self, provider: str, state: str, code: str) -> list[int]:
        self._gc()
        pending = self._pending.pop(state, None)  # un solo uso
        if pending is None or pending.provider != provider:
            raise OAuthError("Inicio de sesión caducado o no válido; vuelve a intentarlo")
        prov = self._provider(provider)
        client_id, client_secret = self._client(provider)
        data = {
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "redirect_uri": pending.redirect_uri,
            "grant_type": "authorization_code",
        }
        if provider == "youtube":
            data["code_verifier"] = pending.verifier
        if provider == "youtube":
            resp = await self.http.post(prov.token_url, data=data)
        else:  # Meta documenta el intercambio del código con GET
            resp = await self.http.get(prov.token_url, params={k: v for k, v in data.items() if k != "grant_type"})
        if resp.status_code != 200:
            raise OAuthError("La plataforma rechazó el código de acceso")
        tokens = resp.json()
        if provider == "youtube":
            return await self._link_youtube(tokens)
        return await self._link_instagram(tokens, client_id, client_secret)

    async def _link_youtube(self, tokens: dict) -> list[int]:
        refresh = tokens.get("refresh_token")
        if not refresh:
            raise OAuthError("Google no entregó refresh token; quita el acceso y conecta de nuevo")
        resp = await self.http.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {tokens['access_token']}"},
        )
        resp.raise_for_status()
        ids = []
        for ch in resp.json().get("items", []):
            handle = ch["snippet"].get("customUrl") or ch["snippet"]["title"]
            ids.append(self._save_account("youtube", ch["id"], handle, {"refresh_token": refresh}))
        if not ids:
            raise OAuthError("Esa cuenta de Google no tiene canal de YouTube")
        return ids

    async def _link_instagram(self, tokens: dict, client_id: str, client_secret: str) -> list[int]:
        graph = f"https://graph.facebook.com/{GRAPH_VERSION}"
        token = tokens.get("access_token")
        if not token:
            raise OAuthError("Meta no entregó el token de acceso")
        resp = await self.http.get(f"{graph}/me/assigned_instagram_accounts",
                                   params={"fields": "id,username", "access_token": token})
        accounts = resp.json().get("data", []) if resp.status_code == 200 else []
        if not accounts:
            # Respaldo: cuentas concedidas según debug_token (granular_scopes.target_ids).
            resp = await self.http.get(f"{graph}/debug_token", params={
                "input_token": token, "access_token": f"{client_id}|{client_secret}"})
            scopes = resp.json().get("data", {}).get("granular_scopes", []) if resp.status_code == 200 else []
            for ig_id in {t for sc in scopes if sc.get("scope", "").startswith("instagram")
                          for t in sc.get("target_ids", [])}:
                r = await self.http.get(f"{graph}/{ig_id}", params={"fields": "id,username", "access_token": token})
                if r.status_code == 200:
                    accounts.append(r.json())
        ids = [self._save_account("instagram", str(a["id"]), "@" + str(a.get("username") or a["id"]),
                                  {"access_token": token}) for a in accounts if a.get("id")]
        if not ids:
            raise OAuthError("No elegiste ninguna cuenta de Instagram (o no es profesional)")
        return ids

    def _save_account(self, platform: str, external_id: str, handle: str, secrets_: dict[str, str]) -> int:
        with self.state.sessions.begin() as db:
            acc = db.scalar(select(Account).where(Account.platform == platform,
                                                  Account.external_id == external_id))
            if acc is None:
                acc = Account(platform=platform, external_id=external_id, handle=handle)
                db.add(acc)
                db.flush()
            acc.handle, acc.status = handle, "active"
            for kind, value in secrets_.items():
                put_secret(db, self.state.vault, f"account:{acc.id}", kind, value)
            record(db, "admin", "account.linked", platform=platform, account=handle)
            return acc.id
