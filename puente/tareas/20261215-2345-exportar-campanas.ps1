# Exporta los textos de las campañas para analizar qué piden (cuentas dedicadas, nombres...). Solo lectura.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-export.py'
@'
import json
from sqlalchemy import select
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import Campaign
st = AppState.build(Settings())
out = []
with st.sessions() as db:
    for c in db.scalars(select(Campaign)):
        raw = c.raw or {}
        desc = ""
        for k in ("description", "desc", "summary", "requirements", "rules"):
            v = raw.get(k)
            if isinstance(v, str):
                desc += "\n" + v
        out.append({"id": c.id, "source": c.source, "name": c.name, "status": c.status, "joined": c.joined,
                    "topic": c.topic, "platforms": c.platforms, "brief": c.brief_text or "", "raw_desc": desc,
                    "raw_keys": sorted(raw.keys())[:40], "manual": (c.rules or {}).get("manual_tasks")})
p = r"C:\Users\fenri\proyectos\puente-logs\campanas-export.json"
open(p, "w", encoding="utf-8").write(json.dumps(out, ensure_ascii=False, default=str))
print("campañas exportadas:", len(out))
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 3
Remove-Item $f
