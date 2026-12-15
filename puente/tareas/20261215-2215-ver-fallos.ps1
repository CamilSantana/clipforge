# Lista los trabajos fallados (dead) para explicarlos.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-dead.py'
@'
from sqlalchemy import select
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.storage.models import Job
st = AppState.build(Settings())
with st.sessions() as db:
    for j in db.scalars(select(Job).where(Job.status == "dead").order_by(Job.id.desc()).limit(30)):
        print("DEAD", j.id, j.kind, j.payload, j.attempts, j.updated_at if hasattr(j, "updated_at") else j.created_at, "|", (j.last_error or "")[:300])
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 32
Remove-Item $f
