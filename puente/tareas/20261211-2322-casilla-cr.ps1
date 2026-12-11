# Arreglo urgente: casilla de requisitos de CR oculta (sr-only). Reenvía a CR las 2 primeras subidas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$f = Join-Path $env:TEMP 'cf-requeue.py'
@'
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import Job
from sqlalchemy import select
st = AppState.build(Settings())
with st.sessions.begin() as db:
    for j in db.scalars(select(Job).where(Job.kind == "cr_submit", Job.status.in_(["queued", "running", "failed"]))):
        j.status = "dead"; j.last_error = "reemplazado por reenvío tras arreglo de casilla"
for pid in (1, 2):
    print("encolado", pid, st.queue.enqueue("cr_submit", {"publication_id": pid}, resource="net", priority=1, max_attempts=2))
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 5
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 150
$g = Join-Path $env:TEMP 'cf-crres.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
for r in c.execute("select id, status, url, cr_status, published_at from publications where id in (1,2)"): print(r)
for r in c.execute("select id, status, attempts, substr(coalesce(last_error,''),1,400) from jobs where kind='cr_submit' order by id desc limit 3"): print(r)
'@ | Set-Content -Encoding UTF8 $g
& .\.venv\Scripts\python.exe $g 2>&1
Remove-Item $g
