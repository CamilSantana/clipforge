"""Reglas del brief que ClipForge NO puede cumplir sola y necesitan a limo.

Si una campaña tiene alguna, el autopiloto no la trabaja hasta que limo marque
"Ya las hice". Si el brief cambia y aparece una tarea nueva, vuelve a pedir el check.
"""

from __future__ import annotations

import hashlib
import re

# (patrón en el brief, tarea para limo)
CHECKS: list[tuple[str, str]] = [
    (r"link in (?:your )?bio|(?:in|to|on) (?:your |the )?bio\b|en (?:tu |la )?bio\b|biograf",
     "Poner en la bio de tus cuentas lo que pide la campaña (Instagram no deja cambiarla por API)."),
    (r"(?<!-)dedicated (?:[\w'&-]+ ){0,3}(?:page|account)s?|new (?:page|account)s?|fan ?page|cuentas? dedicad|p[aá]ginas? dedicad|new pages",
     "Usar cuentas dedicadas solo a esta campaña: elige o crea las cuentas y asígnalas."),
    (r"(?:official|specified|campaign) (?:sound|audio)|set (?:each clip|it) to the (?:official )?sound|"
     r"sonido oficial|audio oficial|usar el sonido",
     "Usar el sonido oficial dentro de la app (TikTok/Instagram); no se puede poner por API."),
    (r"(?:join|unirte a?l?|únete a?l?)\s+(?:our |the |el |nuestro )?[\w ]{0,20}discord|discord (?:is )?(?:required|obligatorio)|must [\w ]{0,30}discord",
     "Unirte al Discord de la campaña, que lo exige."),
    (r"requires? (?:an )?application|apply (?:to|for)|solicitar acceso|requiere solicitar",
     "Solicitar acceso a la campaña en la plataforma y esperar a que te acepten."),
    (r"\bshield\b|screen ?record|grabaci[oó]n de pantalla",
     "Grabación de pantalla o verificación (Shield) desde tu móvil."),
    (r"(?:us|uk|usa|united states|american|au|french|france|german|spanish|brazil(?:ian)?|latam|arab(?:ic)?|"
     r"italian|portuguese|mexican|indian)[ /+,&a-z%]{0,12}(?:audience|viewers)|audience (?:must be|from)|"
     r"only (?:us|uk|usa)\b|(?:us|uk)\s*\+\s*(?:uk|us)|tier ?1 (?:majority|audience|only)",
     "Confirmar que tus cuentas tienen el público del país que pide (EE. UU./Reino Unido…)."),
    (r"google sheet|tracker sheet|spreadsheet|notion|typeform|google form|form to submit|fill (?:out|in) (?:the|this) form",
     "Rellenar el formulario u hoja externa que pide la campaña."),
    (r"submit (?:your )?(?:video )?(?:analytics|insights)|(?:analytics|insights) screenshot|screenshot of (?:your )?(?:analytics|insights)",
     "Mandar en Content Rewards la captura de analíticas del video cuando la campaña la pida (p. ej. al pasar 1.500 vistas)."),
    (r"(?:music|theme)(?: (?:or|and|&) (?:music|theme))? pages? only|post from your (?:music|theme)",
     "Publicar solo desde cuentas de música o temáticas, como pide la campaña: confirma que tus canales sirven."),
    (r"carousel|carrusel|slideshow", "Formato carrusel/slideshow: ClipForge solo hace videos."),
]


MATERIAL_TASK = "Pasar el material de la campaña a ClipForge (bandeja o enlace), si no está en un canal del brief."


# Frases que anulan una regla en la misma oración ("You do not need a dedicated page", "New accounts are fine").
NEGATION = re.compile(r"do not need|don't need|doesn't need|not required|no need|not necessary|(?:is|are) fine|"
                      r"you can post on any|\bno [\w]+-dedicated|questions\?|ask in|no hace falta|no necesitas|no es necesari", re.I)


def _requires(pat: str, text: str) -> bool:
    """True si el patrón aparece en alguna oración que no lo niega."""
    for m in re.finditer(pat, text, re.I):
        start = max(text.rfind(c, 0, m.start()) for c in ".!?\n✔•") + 1
        ends = [i for i in (text.find(c, m.end()) for c in ".!?\n✔•") if i != -1]
        sentence = text[start: min(ends) if ends else len(text)]
        if not NEGATION.search(sentence):
            return True
    return False


def manual_rules(rules: dict | None, brief: str, joined_material: bool = False) -> list[str]:
    """Lista de tareas para limo, sin duplicados y en orden."""
    rules = rules or {}
    low = (brief or "").lower()
    out: list[str] = []
    for pat, task in CHECKS:
        if _requires(pat, low) and task not in out:
            out.append(task)
    # Sin canales autorizados ni enlaces de material: no hay de dónde sacar clips.
    from .material import material_links
    mat = material_links(brief or "")
    has_source = bool(rules.get("source_channels")) or bool(mat["files"] or mat["folders"])
    if not has_source and not joined_material:
        task = "Pasar el material de la campaña a ClipForge (bandeja o enlace), si no está en un canal del brief."
        if task not in out:
            out.append(task)
    return out


def manual_hash(tasks: list[str]) -> str:
    return hashlib.sha256("\n".join(tasks).encode()).hexdigest()[:16]


def manual_pending(rules: dict | None, brief: str, has_material: bool = False) -> list[str]:
    """Tareas aún sin confirmar (vacío = la campaña puede trabajar). Con material ya en ClipForge
    (has_material) la tarea de pasar el material cuenta como hecha."""
    rules = rules or {}
    tasks = manual_rules(rules, brief)
    if not tasks or rules.get("manual_ack") == manual_hash(tasks):
        return []
    left = [t for t in tasks if not (has_material and t == MATERIAL_TASK)]
    return left
