# Despliega: la alerta solo cuenta fallos sin arreglar (48 h y sin un éxito posterior); fallos arriba en Actividad.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_queue.py tests/test_api.py tests/test_clips.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-reencolar.py'
@'
import os, sqlite3, json
from pathlib import Path
from datetime import datetime, timezone
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
row = c.execute("select id from sources where id=1 and status='failed'").fetchone()
if row:
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')
    c.execute("update sources set status='queued', error=null where id=1")
    c.execute("insert into jobs (kind, resource, payload, status, priority, attempts, max_attempts, run_after, created_at) values ('source_import','net',?, 'queued', 100, 0, 2, ?, ?)", (json.dumps({"source_id": 1}), now, now))
    c.commit(); print("reencolado material Samsung")

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 90
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
"== overview jobs: " + ((Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/overview').jobs | ConvertTo-Json -Compress)
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/jobs?limit=8') | ForEach-Object { "$($_.id) $($_.kind) $($_.status) $($_.last_error)" }
(Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/sources?limit=3') | ForEach-Object { "fuente $($_.id) $($_.status) $($_.error)" }
