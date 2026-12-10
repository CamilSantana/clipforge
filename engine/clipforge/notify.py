"""Avisos al móvil por un bot de Telegram.

- El token del bot se guarda cifrado en la bóveda.
- Solo se envía al chat de limo (chat_id fijo); el bot no acepta órdenes de nadie.
- Los mensajes nunca incluyen tokens ni rutas internas.
"""

from __future__ import annotations

import httpx

from .state import AppState
from .storage.secrets_repo import get_secret, put_secret

API = "https://api.telegram.org"
MAX_LEN = 1000


class Notifier:
    def __init__(self, state: AppState, http: httpx.AsyncClient | None = None) -> None:
        self.state = state
        self.http = http or httpx.AsyncClient(timeout=15)

    def configure(self, bot_token: str, chat_id: str) -> None:
        if not chat_id.lstrip("-").isdigit():
            raise ValueError("El chat_id de Telegram es un número")
        with self.state.sessions.begin() as db:
            put_secret(db, self.state.vault, "app:telegram", "bot_token", bot_token)
            put_secret(db, self.state.vault, "app:telegram", "chat_id", chat_id)

    def _creds(self) -> tuple[str, str] | None:
        with self.state.sessions() as db:
            token = get_secret(db, self.state.vault, "app:telegram", "bot_token")
            chat = get_secret(db, self.state.vault, "app:telegram", "chat_id")
        return (token, chat) if token and chat else None

    async def send(self, text: str) -> bool:
        creds = self._creds()
        if creds is None:
            return False
        token, chat = creds
        resp = await self.http.post(f"{API}/bot{token}/sendMessage",
                                    json={"chat_id": chat, "text": text[:MAX_LEN],
                                          "disable_web_page_preview": True})
        return resp.status_code == 200
