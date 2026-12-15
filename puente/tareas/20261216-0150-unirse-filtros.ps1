# Unirse solo: filtra campañas en otro idioma o que piden público de otro país. Muestra uniones hechas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_autojoin.py tests/test_manual_rules.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-aj2.py'
@'
from datetime import UTC, datetime, timedelta
from sqlalchemy import select
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import AuditEvent, Campaign, Job
from clipforge.campaigns.manual import manual_pending
st = AppState.build(Settings())
with st.sessions() as db:
    for e in db.scalars(select(AuditEvent).where(AuditEvent.action.in_(["cr.joined_auto", "cr.joined_detected", "campaign.excluded_full_brief"])).order_by(AuditEvent.id.desc()).limit(10)):
        c = db.get(Campaign, (e.detail or {}).get("campaign_id"))
        print("AUDIT", e.at, e.action, c.name if c else "?", c.status if c else "", "pend:", manual_pending(c.rules, c.brief_text or "", has_material=True) if c else "")
    for j in db.scalars(select(Job).where(Job.kind.in_(["cr_autojoin", "cr_briefs"])).order_by(Job.id.desc()).limit(4)):
        print("JOB", j.id, j.kind, j.status, j.result, (j.last_error or "")[:200])
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 20
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
