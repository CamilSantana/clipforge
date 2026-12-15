# Tareas manuales: ignora reglas negadas ("You do not need a dedicated page", "New accounts are fine").
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_campaigns_sync_rules.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-man2.py'
@'
from sqlalchemy import select, func
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import Campaign, SourceVideo
from clipforge.campaigns.manual import manual_pending
st = AppState.build(Settings())
with st.sessions() as db:
    for c in db.scalars(select(Campaign).where(Campaign.joined == True, Campaign.status == "active")):
        n = db.scalar(select(func.count()).select_from(SourceVideo).where(SourceVideo.campaign_id == c.id))
        from clipforge.storage.models import Clip
        st_ = dict(db.execute(select(SourceVideo.status, func.count()).where(SourceVideo.campaign_id == c.id).group_by(SourceVideo.status)).all())
        er = db.scalars(select(SourceVideo.error).where(SourceVideo.campaign_id == c.id, SourceVideo.error.is_not(None)).limit(2)).all()
        print("  fuentes por estado:", st_, "| errores:", [str(e)[:120] for e in er])
        print("CAMP", c.id, c.name, "| pendiente:", manual_pending(c.rules, c.brief_text or "", has_material=True), "| fuentes:", n, "| canales:", (c.rules or {}).get("source_channels"))
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 8
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
