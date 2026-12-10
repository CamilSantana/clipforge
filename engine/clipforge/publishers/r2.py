"""Hosting temporal en Cloudflare R2 para publicar en Instagram.

La API de Instagram no recibe el archivo: pide una URL pública. ClipForge sube el clip
a un bucket privado de R2 y le da a Instagram un enlace firmado que caduca en 1 hora;
al terminar, borra el archivo. Las claves de R2 se guardan cifradas en la bóveda.
Firma AWS Signature V4 (R2 es compatible con S3) con URLs prefirmadas.
"""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

import httpx


@dataclass(frozen=True)
class R2Config:
    account_id: str
    access_key: str
    secret_key: str
    bucket: str

    @property
    def host(self) -> str:
        return f"{self.account_id}.r2.cloudflarestorage.com"


def _sign(key: bytes, msg: str) -> bytes:
    return hmac.new(key, msg.encode(), hashlib.sha256).digest()


def presign(method: str, host: str, path: str, access_key: str, secret_key: str, *, region: str = "auto",
            expires: int = 3600, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    amz_date = now.strftime("%Y%m%dT%H%M%SZ")
    day = now.strftime("%Y%m%d")
    scope = f"{day}/{region}/s3/aws4_request"
    params = {
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256",
        "X-Amz-Credential": f"{access_key}/{scope}",
        "X-Amz-Date": amz_date,
        "X-Amz-Expires": str(expires),
        "X-Amz-SignedHeaders": "host",
    }
    query = "&".join(f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(params.items()))
    canonical_path = quote(path, safe="/-_.~")
    canonical = f"{method}\n{canonical_path}\n{query}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD"
    to_sign = f"AWS4-HMAC-SHA256\n{amz_date}\n{scope}\n{hashlib.sha256(canonical.encode()).hexdigest()}"
    k = _sign(_sign(_sign(_sign(f"AWS4{secret_key}".encode(), day), region), "s3"), "aws4_request")
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{canonical_path}?{query}&X-Amz-Signature={signature}"


class R2:
    def __init__(self, cfg: R2Config, http: httpx.AsyncClient | None = None) -> None:
        self.cfg = cfg
        self.http = http or httpx.AsyncClient(timeout=httpx.Timeout(30, write=600))

    def _url(self, method: str, key: str, expires: int = 3600) -> str:
        return presign(method, self.cfg.host, f"/{self.cfg.bucket}/{key}", self.cfg.access_key,
                       self.cfg.secret_key, expires=expires)

    async def put_file(self, path: Path, key: str) -> None:
        size = path.stat().st_size

        async def body():
            with path.open("rb") as fh:
                while chunk := fh.read(1 << 20):
                    yield chunk

        r = await self.http.put(self._url("PUT", key), content=body(),
                                headers={"Content-Type": "video/mp4", "Content-Length": str(size)})
        if r.status_code not in (200, 201):
            raise RuntimeError(f"R2 rechazó la subida ({r.status_code})")

    def get_url(self, key: str, expires: int = 3600) -> str:
        return self._url("GET", key, expires)

    async def delete(self, key: str) -> None:
        await self.http.delete(self._url("DELETE", key, 300))
