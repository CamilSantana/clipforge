# Arreglo: clips cuyo video original ya no está en el disco caducan (no fallan) + limpieza compara rutas sin mayúsculas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_cleanup.py tests/test_board.py tests/test_queue.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-gone.py'
@'
from pathlib import Path
from sqlalchemy import select
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import Clip, Job, SourceVideo
st = AppState.build(Settings())
with st.sessions.begin() as db:
    ids = set()
    for j in db.scalars(select(Job).where(Job.id.between(1713, 1720))):
        ids.add(j.payload.get("clip_id"))
    srcs = {}
    for cid in ids:
        c = db.get(Clip, cid)
        srcs[c.source_id] = db.get(SourceVideo, c.source_id)
    for sid, s in srcs.items():
        print("FUENTE", sid, s.status, s.created_at, "path=", s.path, "existe=", bool(s.path and Path(s.path).exists()))
    n = 0
    for c in db.scalars(select(Clip).where(Clip.status.in_(["candidate", "rendering"]))):
        s = db.get(SourceVideo, c.source_id)
        if not (s and s.path and Path(s.path).exists()):
            c.status = "expired"; n += 1
    print("clips caducados (sin video original):", n)
    left = [c for c in db.scalars(select(Clip).where(Clip.status == "candidate"))]
    print("candidatos que quedan con video:", len(left))
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 15
Remove-Item $f
$d = Join-Path $env:LOCALAPPDATA 'ClipForge\media\sources'
Get-ChildItem $d -File | Select-Object -First 15 | ForEach-Object { "ARCHIVO {0} {1:N0} MB {2}" -f $_.Name, ($_.Length/1MB), $_.LastWriteTime }
Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log') -Tail 4000 | Select-String 'disk.cleanup|orphan|limpieza' | Select-Object -Last 5
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
