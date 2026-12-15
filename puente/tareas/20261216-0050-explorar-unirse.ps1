# Explora el botón "Unirse" de Content Rewards (limo autorizó unirse solo, 15-dic). Lista candidatas y abre el diálogo de la mejor.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$f = Join-Path $env:TEMP 'cf-join.py'
@'
import asyncio, json
from sqlalchemy import select
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import Campaign
from clipforge.campaigns.manual import manual_rules
from clipforge.campaigns import cr_submitter as cr
st = AppState.build(Settings())
rows = []
with st.sessions() as db:
    for c in db.scalars(select(Campaign).where(Campaign.source == "contentrewards", Campaign.status == "active", Campaign.joined == False)):
        yt = (c.cpm or {}).get("youtube")
        rows.append((c.topic, yt or 0, c.id, c.name[:60], c.url, c.platforms, c.budget_total, c.budget_spent, manual_rules(c.rules, c.brief_text or "")))
rows.sort(key=lambda r: (r[0] or "", -r[1]))
for r in rows:
    print("CAND", r[0], "yt$", r[1], "| id", r[2], r[3], "|", r[5], "| pres", r[6], r[7], "| manual", r[8], "|", r[4])
best = [r for r in rows if r[1] and r[4] and r[0] in ("streamers", "sports", "film", "general")]
best.sort(key=lambda r: -r[1])
if best:
    url = best[0][4]
    print("EXPLORAR", best[0][3], url)
    async def go():
        a = await cr.explore(st.settings.data_dir, url)
        print("BOTONES", a["buttons"][:40])
        try:
            b = await cr.explore(st.settings.data_dir, url, click_text="Unirse a la campaña")
            print("TRAS CLIC botones", b["buttons"][:40])
            print("TRAS CLIC dialogos", b["dialogs"])
            print("TRAS CLIC inputs", b["inputs"])
            print("TRAS CLIC url", b["url"])
        except Exception as e:
            print("CLIC ERROR", type(e).__name__, str(e)[:300])
    asyncio.run(go())
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 120
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
