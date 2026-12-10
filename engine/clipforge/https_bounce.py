"""Rebote https local para el inicio de sesión de Meta.

Meta exige que la URI de redirección use https, pero ClipForge escucha en
http://127.0.0.1. Este servidor mínimo escucha solo en 127.0.0.1 con un
certificado autofirmado para "localhost" y únicamente reenvía
/oauth/callback/instagram al motor (misma máquina). No guarda nada: el código
de un solo uso sigue protegido por el parámetro state y PKCE.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import logging
import threading
from pathlib import Path
from urllib.parse import urlencode

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse
from starlette.routing import Route

log = logging.getLogger(__name__)
ALLOWED = {"instagram"}
FORWARD_PARAMS = ("code", "state", "error", "error_reason", "error_description")


def ensure_cert(cert_dir: Path) -> tuple[Path, Path]:
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert, key = cert_dir / "localhost.pem", cert_dir / "localhost.key"
    if cert.is_file() and key.is_file():
        return cert, key
    pk = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.timezone.utc)
    crt = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
           .public_key(pk.public_key()).serial_number(x509.random_serial_number())
           .not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=3650))
           .add_extension(x509.SubjectAlternativeName([
               x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
           .sign(pk, hashes.SHA256()))
    key.write_bytes(pk.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()))
    cert.write_bytes(crt.public_bytes(serialization.Encoding.PEM))
    return cert, key


def build_app(engine_port: int) -> Starlette:
    async def bounce(request: Request):
        provider = request.path_params["provider"]
        if provider not in ALLOWED:
            return PlainTextResponse("No encontrado", status_code=404)
        params = {k: request.query_params[k][:2048] for k in FORWARD_PARAMS if k in request.query_params}
        target = f"http://127.0.0.1:{engine_port}/oauth/callback/{provider}?{urlencode(params)}"
        resp = RedirectResponse(target, status_code=302)
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return Starlette(routes=[Route("/oauth/callback/{provider}", bounce, methods=["GET"])])


def start_in_thread(engine_port: int, port: int, cert_dir: Path) -> threading.Thread | None:
    import uvicorn
    try:
        cert, key = ensure_cert(cert_dir)
        config = uvicorn.Config(build_app(engine_port), host="127.0.0.1", port=port, ssl_certfile=str(cert),
                                ssl_keyfile=str(key), log_level="warning", log_config=None,
                                server_header=False, proxy_headers=False)
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None  # type: ignore[method-assign]
        thread = threading.Thread(target=server.run, name="https-bounce", daemon=True)
        thread.start()
        return thread
    except Exception:  # noqa: BLE001 - sin rebote, solo falla Instagram
        log.exception("No se pudo iniciar el rebote https en el puerto %s", port)
        return None
