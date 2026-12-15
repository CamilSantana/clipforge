# Arreglo: la limpieza borraba las transcripciones (.transcript.json) de las fuentes; ahora se guardan
# y si falta una se rehace sola. Re-encola los clips que se quedaron a medias.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_cleanup.py tests/test_board.py tests/test_clips.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-requeue.py'
@'
from sqlalchemy import select
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import Clip, Job
st = AppState.build(Settings())
with st.sessions() as db:
    active = {j.payload.get("clip_id") for j in db.scalars(select(Job).where(Job.kind.in_(["render", "inspect", "retranscribe"]), Job.status.in_(["queued", "running"])))}
    stuck = [c.id for c in db.scalars(select(Clip).where(Clip.status == "rendering")) if c.id not in active]
for cid in stuck:
    st.queue.enqueue("render", {"clip_id": cid}, resource="cpu", priority=20, max_attempts=3)
print("clips re-encolados:", stuck)
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 3
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
