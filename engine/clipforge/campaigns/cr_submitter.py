"""Enviador de Content Rewards: entrega el enlace de un clip publicado a su campaña.

Content Rewards no tiene API para clippers y exige enviar cada post en los 30 minutos
siguientes a publicarlo (términos para clippers, 7.12). Este módulo maneja un navegador
propio en esta máquina (Edge con un perfil aparte dentro de data_dir/cr-browser):

- El usuario inicia sesión UNA vez en una ventana visible (contraseña y códigos los pone
  él). Chromium guarda las cookies cifradas con DPAPI de Windows, en su perfil de usuario.
- Solo se navega a contentrewards.com y whop.com (y sus subdominios).
- Los pasos del formulario viven en data_dir/cr-steps.json para poder ajustarlos sin
  tocar código cuando la web cambie.
- Si aparece un captcha, la sesión se cierra o falta un botón, se detiene y avisa:
  nunca intenta saltarse una verificación.
- En modo ensayo no se envía nada: solo se simula y se registra.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger("clipforge.cr_submitter")

ALLOWED_HOSTS = ("contentrewards.com", "whop.com")
LOGIN_URL = "https://contentrewards.com/c/discover"
SUBMIT_WINDOW = timedelta(minutes=30)
CAPTCHA_HINTS = ("captcha", "verify you are human", "verifica que eres humano", "are you a robot",
                 "challenges.cloudflare.com", "hcaptcha", "recaptcha", "turnstile")

# Pasos por defecto (se aprenden con la sesión real y se guardan en cr-steps.json).
DEFAULT_STEPS: list[dict[str, Any]] = [
    {"action": "goto", "url": "{campaign_url}"},
    # La interfaz sale en el idioma de la cuenta (limo la ve en español: "Enviar clip").
    {"action": "click", "role": "button", "name": r"^\s*(enviar clip|submit clip|submit post|submit)\s*$"},
    {"action": "fill", "placeholder": r"pega un enlace|paste a link|link|url|enlace", "value": "{post_url}"},
    # Casilla "He leído los requisitos y acepto…": solo se marca si limo dio su permiso en ClipForge.
    {"action": "check", "css": "[role=dialog] input[type=checkbox]", "consent": True},
    {"action": "click", "role": "button", "name": r"^\s*(enviar clip|submit clip|enviar|submit)\s*$", "last": True},
    {"action": "expect_text", "any": ["submitted", "under review", "pending", "enviado", "en revisión"]},
]


class CRError(RuntimeError):
    pass


class CRConsentError(CRError):
    """El formulario pide aceptar requisitos y limo no ha dado permiso para hacerlo en su nombre."""


class CRNotListedError(CRError):
    """Se pulsó enviar pero el post no aparece en "Tus envíos" (cuenta no vinculada, enlace rechazado...)."""


class CRAuthError(CRError):
    """No hay sesión: el usuario debe iniciar sesión en la ventana del enviador."""


class CRCaptchaError(CRError):
    """La web pidió una verificación humana: se detiene y avisa."""


def host_allowed(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)


def profile_dir(data_dir: Path) -> Path:
    return data_dir / "cr-browser"


def steps_path(data_dir: Path) -> Path:
    return data_dir / "cr-steps.json"


def load_steps(data_dir: Path) -> list[dict[str, Any]]:
    p = steps_path(data_dir)
    if p.exists():
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except ValueError:
            log.warning("cr-steps.json no es válido; uso los pasos por defecto")
    return DEFAULT_STEPS


SUBMISSIONS_URL = "https://contentrewards.com/c/submissions"


def post_key(post_url: str) -> str | None:
    """Id corto del post para buscarlo en la lista de envíos (YouTube, Instagram, TikTok)."""
    m = (re.search(r"(?:shorts/|watch\?v=|youtu\.be/)([\w-]{11})", post_url)
         or re.search(r"instagram\.com/(?:reel|p)/([\w-]+)", post_url)
         or re.search(r"tiktok\.com/.+/video/(\d+)", post_url))
    return m.group(1) if m else None


def render(value: str, ctx: dict[str, str]) -> str:
    return re.sub(r"\{(\w+)\}", lambda m: ctx.get(m.group(1), m.group(0)), value)


def within_window(published_at: datetime, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    pub = published_at if published_at.tzinfo else published_at.replace(tzinfo=UTC)
    return now - pub <= SUBMIT_WINDOW


def looks_like_captcha(text: str, frame_urls: list[str]) -> bool:
    low = text.lower()
    return any(h in low for h in CAPTCHA_HINTS) or any(
        any(h in u.lower() for h in ("captcha", "turnstile", "challenges.cloudflare.com")) for u in frame_urls)


async def _guard(page) -> None:
    """Corta si la página salió de los dominios permitidos, pide captcha o perdió la sesión."""
    if not host_allowed(page.url):
        raise CRError(f"Navegación fuera de Content Rewards/Whop: {urlparse(page.url).hostname}")
    body = (await page.inner_text("body"))[:20000]
    if looks_like_captcha(body, [f.url for f in page.frames]):
        raise CRCaptchaError("Content Rewards pidió una verificación humana")
    if re.search(r"\b(log ?in|sign ?in|iniciar sesi[oó]n)\b", body[:3000], re.I) and "/login" in page.url:
        raise CRAuthError("La sesión de Content Rewards caducó; vuelve a iniciar sesión en el enviador")


def _locator(page, step: dict[str, Any]):
    if "role" in step:
        loc = page.get_by_role(step["role"], name=re.compile(step.get("name", ""), re.I))
    elif "placeholder" in step:
        loc = page.get_by_placeholder(re.compile(step["placeholder"], re.I))
    elif "label" in step:
        loc = page.get_by_label(re.compile(step["label"], re.I))
    elif "css" in step:
        loc = page.locator(step["css"])
    else:
        loc = page.get_by_text(re.compile(rf"^\s*{re.escape(step['text'])}\s*$", re.I))
    return loc.last if step.get("last") else loc.first


_PROFILE_LOCK = asyncio.Lock()  # el perfil de Edge solo admite un navegador a la vez


async def _launch(data_dir: Path, *, headless: bool):
    """Abre Edge con el perfil de CR. Espera su turno: varios trabajos no pueden usar el perfil a la vez."""
    from playwright.async_api import async_playwright

    await _PROFILE_LOCK.acquire()
    pw = None
    try:
        pw = await async_playwright().start()
        for attempt in range(3):
            try:
                ctx = await pw.chromium.launch_persistent_context(
                    str(profile_dir(data_dir)), channel="msedge", headless=headless,
                    viewport={"width": 1280, "height": 900}, locale="es-ES")
                return pw, ctx
            except Exception:  # noqa: BLE001 - perfil aún bloqueado por un Edge que se está cerrando
                if attempt == 2:
                    raise
                if attempt == 1:
                    await asyncio.to_thread(_kill_stale_edge, data_dir)
                await asyncio.sleep(5)
    except BaseException:
        if pw is not None:
            await pw.stop()
        _PROFILE_LOCK.release()
        raise


def _kill_stale_edge(data_dir: Path) -> None:
    """Cierra solo los Edge que ClipForge abrió con SU perfil (quedaron colgados y bloquean el perfil)."""
    import subprocess
    import sys
    if sys.platform != "win32":
        return
    prof = str(profile_dir(data_dir)).replace("'", "''")
    cmd = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | Where-Object { $_.CommandLine -like "
           f"'*{prof}*' }} | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }}")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], timeout=30,
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log.warning("Cerrados Edge colgados del perfil de Content Rewards")
    except Exception:  # noqa: BLE001
        log.exception("No se pudieron cerrar los Edge colgados")


async def _close(pw, ctx) -> None:
    try:
        try:
            await ctx.close()
        finally:
            await pw.stop()
    finally:
        if _PROFILE_LOCK.locked():
            _PROFILE_LOCK.release()


async def login_window(data_dir: Path, wait_minutes: int = 10) -> bool:
    """Abre la ventana visible para que el usuario inicie sesión; espera hasta que haya sesión."""
    pw, ctx = await _launch(data_dir, headless=False)
    try:
        page = ctx.pages[0] if ctx.pages else await ctx.new_page()
        await page.goto(LOGIN_URL)
        deadline = asyncio.get_running_loop().time() + wait_minutes * 60
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(5)
            if await is_logged_in(ctx):
                return True
        return False
    finally:
        await _close(pw, ctx)


SESSION_COOKIES = ("__host-cr-session", "__host-cr-access-token")


async def is_logged_in(ctx) -> bool:
    cookies = await ctx.cookies(["https://contentrewards.com"])
    return any(c["name"].lower() in SESSION_COOKIES for c in cookies)


UUID_RE = re.compile(r"/c/campaigns/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})")


async def joined_campaigns(data_dir: Path) -> set[str]:
    """Campañas a las que estás unido (página 'Mis campañas' de Content Rewards)."""
    pw, ctx = await _launch(data_dir, headless=True)
    try:
        if not await is_logged_in(ctx):
            raise CRAuthError("No hay sesión de Content Rewards; inicia sesión en el enviador")
        page = await ctx.new_page()
        await page.goto("https://contentrewards.com/c/campaigns", wait_until="domcontentloaded")
        await page.wait_for_timeout(5000)
        await _guard(page)
        hrefs = await page.eval_on_selector_all("main a[href*='/c/campaigns/'], a[href*='/c/campaigns/']",
                                                "els => els.map(e => e.getAttribute('href'))")
        # La barra lateral también enlaza campañas: si existe <main>, solo cuenta lo de dentro.
        main_hrefs = await page.eval_on_selector_all("main a[href*='/c/campaigns/']",
                                                     "els => els.map(e => e.getAttribute('href'))")
        source = main_hrefs or hrefs
        return {m.group(1) for h in source if h and (m := UUID_RE.search(h))}
    finally:
        await _close(pw, ctx)


async def my_campaigns_text(data_dir: Path) -> dict[str, Any]:
    """Texto e ids de 'Mis campañas' (solo lectura) para saber a qué campañas te uniste."""
    pw, ctx = await _launch(data_dir, headless=True)
    try:
        if not await is_logged_in(ctx):
            raise CRAuthError("No hay sesión de Content Rewards; inicia sesión en el enviador")
        page = await ctx.new_page()
        await page.goto("https://contentrewards.com/c/campaigns", wait_until="domcontentloaded")
        await page.wait_for_timeout(6000)
        await _guard(page)
        data = await page.evaluate("""() => {
          const root = document.querySelector('main') || document.body;
          return {text: root.innerText.slice(0, 40000),
                  hrefs: [...root.querySelectorAll("a[href*='/c/campaigns/']")].map(a => a.getAttribute('href'))};
        }""")
        ids = {m.group(1) for h in data["hrefs"] if h and (m := UUID_RE.search(h))}
        if not ids:
            # "Ver campaña" es un botón sin enlace: se pulsa (solo navega), se apunta la URL y se vuelve atrás.
            name = re.compile(r"^\s*(ver campa[nñ]a|view campaign)\s*$", re.I)
            for i in range(min(await page.get_by_text(name).count(), 20)):
                try:
                    await page.get_by_text(name).nth(i).click(timeout=8000)
                    await page.wait_for_timeout(2500)
                    if m := UUID_RE.search(page.url):
                        ids.add(m.group(1))
                    await page.go_back(wait_until="domcontentloaded")
                    await page.wait_for_timeout(3500)
                    await _guard(page)
                except CRError:
                    raise
                except Exception:  # noqa: BLE001 - un botón que no responde no impide leer el resto
                    continue
        return {"text": data["text"], "ids": sorted(ids)}
    finally:
        await _close(pw, ctx)


def page_joined(text: str) -> bool:
    """CR pega el texto sin espacios ("Mostrar másSe unióLanzada"), así que no se usan límites de palabra.
    Unido = dice "Se unió"/"Enviar clip" y no ofrece "Unirse a la campaña"."""
    low = text.lower()
    if re.search(r"unirse a la campa[nñ]a|join (the )?campaign", low):
        return False
    return bool(re.search(r"se uni[oó]|enviar clip|submit (a )?clip|joined", low))


def page_platforms(text: str) -> dict[str, float]:
    """CPM por red de la página de una campaña: "TikTokPor cada 1K visualizaciones$0,50"."""
    out: dict[str, float] = {}
    for m in re.finditer(r"(TikTok|Instagram|YouTube|X|Twitter)\s*(?:Por cada 1K visualizaciones|Per 1K views)\s*\$\s*([\d.,]+)",
                         text, re.I):
        name = m.group(1).lower().replace("twitter", "x")
        val = m.group(2).replace(".", "").replace(",", ".") if "," in m.group(2) else m.group(2)
        try:
            out.setdefault(name, float(val))
        except ValueError:
            continue
    return out


TAB_WORDS = r"^\s*(recursos|resources|requisitos|requirements|brief|detalles|details|reglas|rules|guidelines|materiales|assets)\s*$"


async def read_campaign(data_dir: Path, url: str) -> dict[str, Any]:
    """Lee (solo lectura) el brief completo y los recursos de una campaña con tu sesión.
    No pulsa nada que envíe, acepte o se una: solo pestañas de información."""
    if not host_allowed(url):
        raise CRError("Solo se leen campañas de Content Rewards/Whop")
    pw, ctx = await _launch(data_dir, headless=True)
    try:
        if not await is_logged_in(ctx):
            raise CRAuthError("No hay sesión de Content Rewards; inicia sesión en el enviador")
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded")
        await page.wait_for_timeout(5000)
        await _guard(page)
        texts: list[str] = []
        links: set[str] = set()

        async def grab() -> None:
            data = await page.evaluate("""() => {
              const root = document.querySelector('main') || document.body;
              const clone = root.cloneNode(true);
              clone.querySelectorAll('[role=dialog],nav,aside,form,input,textarea').forEach(e => e.remove());
              return {text: (clone.innerText || '').slice(0, 20000),
                      links: [...root.querySelectorAll('a[href^="http"]')].map(a => a.href).slice(0, 200)};
            }""")
            if data["text"] and data["text"] not in texts:
                texts.append(data["text"])
            links.update(h for h in data["links"] if not host_allowed(h))

        await grab()
        tabs = page.get_by_role("tab", name=re.compile(TAB_WORDS, re.I))
        for i in range(min(await tabs.count(), 6)):
            try:
                await tabs.nth(i).click(timeout=5000)
                await page.wait_for_timeout(1500)
                await _guard(page)
                await grab()
            except CRError:
                raise
            except Exception:  # noqa: BLE001 - una pestaña que no responde no impide leer el resto
                continue
        full = "\n\n".join(texts)[:30000]
        title = (await page.evaluate("() => (document.querySelector('main h1, h1') || {}).innerText || ''")
                 or "").strip()[:200]
        return {"text": full, "links": sorted(links)[:200],
                "joined": page_joined(full), "title": title}
    finally:
        await _close(pw, ctx)


async def explore(data_dir: Path, url: str, click_text: str | None = None) -> dict[str, Any]:
    """Lista botones, campos y diálogos de una página (sin datos personales) para aprender el formulario."""
    if not host_allowed(url):
        raise CRError("Solo se exploran páginas de Content Rewards/Whop")
    pw, ctx = await _launch(data_dir, headless=True)
    try:
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded")
        await page.wait_for_timeout(4000)
        await _guard(page)
        if click_text:
            await _locator(page, {"role": "button", "name": rf"^\s*{re.escape(click_text)}\s*$"}).click(timeout=10000)
            await page.wait_for_timeout(2500)
        info = await page.evaluate("""() => {
          const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
          const txt = e => (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0, 60);
          return {
            url: location.pathname,
            buttons: [...document.querySelectorAll('button,[role=button],a[href*="submit"]')].filter(vis).map(txt).filter(Boolean).slice(0, 60),
            inputs: [...document.querySelectorAll('input,textarea,select')].filter(vis).map(e => ({tag: e.tagName, type: e.type,
                     name: e.name, placeholder: e.placeholder, label: e.getAttribute('aria-label') || ''})).slice(0, 30),
            dialogs: [...document.querySelectorAll('[role=dialog]')].filter(vis).map(e => e.innerText.slice(0, 400)),
            links: [...new Set([...document.querySelectorAll('a[href]')].map(a => a.getAttribute('href'))
                     .filter(h => h && h.startsWith('/') && !h.startsWith('//')).map(h => h.split('?')[0]))].slice(0, 80),
          };
        }""")
        info["logged_in"] = await is_logged_in(ctx)
        # Solo nombres de cookies (nunca valores) para ajustar la detección de sesión.
        info["cookie_names"] = sorted({c["name"] for c in await ctx.cookies()})[:60]
        return info
    finally:
        await _close(pw, ctx)


async def join_campaign(data_dir: Path, url: str) -> dict[str, Any]:
    """Pulsa "Unirse a la campaña" (limo autorizó el 15-dic que ClipForge se una sola a las campañas que
    encajan). CR une al instante, sin diálogo; se comprueba que la página pase a decir "Enviar clip"."""
    if not host_allowed(url):
        raise CRError("Solo se une a campañas de Content Rewards")
    pw, ctx = await _launch(data_dir, headless=True)
    try:
        if not await is_logged_in(ctx):
            raise CRAuthError("No hay sesión de Content Rewards; inicia sesión en el enviador")
        page = await ctx.new_page()
        await page.goto(url, wait_until="domcontentloaded")
        await page.wait_for_timeout(4000)
        await _guard(page)
        if page_joined(await page.inner_text("body")):
            return {"joined": True, "already": True}
        btn = page.get_by_role("button", name=re.compile(r"^\s*(unirse a la campa[nñ]a|join (the )?campaign)\s*$", re.I))
        if not await btn.count():
            raise CRError("La página no ofrece el botón de unirse")
        await btn.first.click(timeout=10000)
        await page.wait_for_timeout(3000)
        await _guard(page)
        body = await page.inner_text("body")
        if looks_like_captcha(body, [f.url for f in page.frames]):
            raise CRCaptchaError("Content Rewards pidió una verificación humana")
        if not page_joined(body):
            await page.reload(wait_until="domcontentloaded")
            await page.wait_for_timeout(3000)
            body = await page.inner_text("body")
        return {"joined": page_joined(body), "already": False}
    finally:
        await _close(pw, ctx)


async def _check_box(page, loc) -> None:
    """Marca una casilla aunque el <input> esté oculto (clase sr-only) y lo visible sea su etiqueta."""
    loc = loc.first
    await loc.wait_for(state="attached", timeout=15000)
    if await loc.is_checked():
        return
    tries = [
        lambda: loc.check(timeout=4000),
        # El input oculto suele estar dentro (o al lado) de una <label> visible: se pulsa la etiqueta.
        lambda: loc.locator("xpath=ancestor::label[1]").click(timeout=4000),
        lambda: page.locator("[role=dialog] label:has(input[type=checkbox])").first.click(timeout=4000),
        lambda: page.locator("[role=dialog] [role=checkbox]").first.click(timeout=4000),
        lambda: loc.check(force=True, timeout=4000),
    ]
    for attempt in tries:
        try:
            await attempt()
        except Exception:  # noqa: BLE001 - se prueba la siguiente forma
            pass
        await page.wait_for_timeout(300)
        if await loc.is_checked():
            return
    raise CRError("No se pudo marcar la casilla de requisitos de Content Rewards")


async def submit(data_dir: Path, campaign_url: str, post_url: str, caption: str = "",
                 steps: list[dict[str, Any]] | None = None, accept_requirements: bool = False) -> dict[str, Any]:
    if not host_allowed(campaign_url):
        raise CRError("La campaña no es de Content Rewards")
    ctx_vars = {"campaign_url": campaign_url, "post_url": post_url, "caption": caption}
    pw, ctx = await _launch(data_dir, headless=True)
    try:
        if not await is_logged_in(ctx):
            raise CRAuthError("No hay sesión de Content Rewards; inicia sesión en el enviador")
        page = await ctx.new_page()
        for step in steps or load_steps(data_dir):
            action = step["action"]
            if action == "goto":
                url = render(step["url"], ctx_vars)
                if not host_allowed(url):
                    raise CRError("Paso con URL fuera de Content Rewards/Whop")
                await page.goto(url, wait_until="domcontentloaded")
                await page.wait_for_timeout(2500)
            elif action == "click":
                await _locator(page, step).click(timeout=15000)
                await page.wait_for_timeout(1500)
            elif action == "fill":
                await _locator(page, step).fill(render(step["value"], ctx_vars), timeout=15000)
            elif action == "check":
                if step.get("consent") and not accept_requirements:
                    raise CRConsentError("Content Rewards pide aceptar los requisitos y no hay permiso para hacerlo")
                await _check_box(page, _locator(page, step))
            elif action == "expect_text":
                await page.wait_for_timeout(2500)
                body = (await page.inner_text("body")).lower()
                if not any(t.lower() in body for t in step["any"]):
                    raise CRError("No apareció la confirmación del envío; revisa el formulario")
            await _guard(page)
        # Lo que dijo el formulario al final (p. ej. "esta cuenta no está vinculada").
        dialog_text = ""
        try:
            dlg = page.locator("[role=dialog]")
            if await dlg.count():
                dialog_text = re.sub(r"\s+", " ", await dlg.first.inner_text(timeout=3000))[:300]
        except Exception:  # noqa: BLE001
            pass
        # Prueba de verdad: el post tiene que aparecer en "Tus envíos". El texto de la página no basta.
        key = post_key(post_url)
        if key:
            found, ids_visible = False, False
            for _ in range(3):
                await page.goto(SUBMISSIONS_URL, wait_until="domcontentloaded")
                await page.wait_for_timeout(4000)
                html = await page.content()
                ids_visible = ids_visible or bool(re.search(r"(?:shorts/|watch\?v=|youtu\.be/|/reel/)[\w-]{6,}", html))
                if key in html:
                    found = True
                    break
            # Si la lista no muestra enlaces no se puede comprobar: no es un fallo (y no se reintenta).
            if not found and ids_visible:
                raise CRNotListedError("Content Rewards no muestra el envío en 'Tus envíos'"
                                       + (f". El formulario decía: {dialog_text}" if dialog_text else ""))
            return {"ok": True, "verified": found, "dialog": dialog_text}
        return {"ok": True, "verified": False, "dialog": dialog_text}
    finally:
        await _close(pw, ctx)


CONSENT_FILE = "cr-consent.json"


def consent_given(state) -> bool:
    """limo autoriza marcar "He leído los requisitos y acepto…" en cada envío (POST /api/cr/consent)."""
    import json
    f = Path(state.settings.data_dir) / CONSENT_FILE
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("accept_requirements") is True
    except (OSError, ValueError):
        return False


def set_consent(state, value: bool, who: str) -> None:
    import json
    from datetime import UTC, datetime
    f = Path(state.settings.data_dir) / CONSENT_FILE
    f.write_text(json.dumps({"accept_requirements": bool(value), "by": who,
                             "at": datetime.now(UTC).isoformat()}), encoding="utf-8")


def make_cr_handler(state, notify=None):
    """Trabajo 'cr_submit': envía a Content Rewards el post recién publicado."""
    from ..audit import record
    from ..jobs.worker import PermanentError
    from ..storage.models import Campaign, Publication

    async def handle(payload: dict[str, Any]) -> dict[str, Any]:
        pid = int(payload["publication_id"])
        with state.sessions() as db:
            pub = db.get(Publication, pid)
            camp = db.get(Campaign, pub.campaign_id) if pub and pub.campaign_id else None
        if pub is None or camp is None or camp.source != "contentrewards":
            return {"skipped": "sin campaña de Content Rewards"}
        if not camp.joined:
            return {"skipped": "no estás unido a esa campaña"}
        if not pub.url:
            raise PermanentError("La publicación no tiene enlace")
        if pub.status == "simulated" or state.settings.dry_run:
            with state.sessions.begin() as db:
                db.get(Publication, pid).cr_status = "ensayo"
                record(db, "worker", "cr.simulated", publication_id=pid, campaign=camp.name)
            return {"simulated": True}
        if not within_window(pub.published_at or pub.created_at):
            with state.sessions.begin() as db:
                db.get(Publication, pid).cr_status = "tarde"
                record(db, "worker", "cr.too_late", publication_id=pid)
            raise PermanentError("Pasaron más de 30 minutos desde la publicación")
        campaign_url = camp.url or f"https://contentrewards.com/c/campaigns/{camp.external_id}"
        try:
            out = await submit(state.settings.data_dir, campaign_url, pub.url, pub.description or "",
                               accept_requirements=consent_given(state))
        except (CRAuthError, CRCaptchaError, CRConsentError) as exc:
            with state.sessions.begin() as db:
                db.get(Publication, pid).cr_status = "detenido"
                record(db, "worker", "cr.stopped", publication_id=pid, reason=str(exc))
            if notify:
                await notify(f"⛔ Enviador de Content Rewards detenido: {exc}")
            raise PermanentError(str(exc)) from exc
        except CRNotListedError as exc:
            # No se reintenta: reenviar podría duplicar el envío. Se avisa con lo que dijo el formulario.
            with state.sessions.begin() as db:
                db.get(Publication, pid).cr_status = "no_aparece"
                record(db, "worker", "cr.not_listed", publication_id=pid, error=str(exc)[:300])
            if notify:
                await notify(f"⚠️ {pub.url} no quedó enviado a Content Rewards ({camp.name}): {exc}")
            raise PermanentError(str(exc)) from exc
        with state.sessions.begin() as db:
            db.get(Publication, pid).cr_status = "enviado" if out.get("verified") else "enviado_sin_confirmar"
            record(db, "worker", "cr.submitted", publication_id=pid, campaign=camp.name,
                   verified=bool(out.get("verified")), dialog=out.get("dialog", ""))
        return out

    return handle
