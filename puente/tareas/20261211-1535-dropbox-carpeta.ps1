# Despliega: carpetas de Dropbox (llegan como .zip) se abren y se importan sus videos; reintenta el material de Mumford.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_clips.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-req.py'
@'
import os, sqlite3, json
from pathlib import Path
from datetime import datetime, timezone
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')
c.execute("update sources set status='queued', error=null where id=2")
c.execute("insert into jobs (kind, resource, payload, status, priority, attempts, max_attempts, run_after, created_at) values ('source_import','net',?, 'queued', 100, 0, 2, ?, ?)", (json.dumps({"source_id": 2}), now, now))
c.commit(); print("reencolado material Mumford")

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 480
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
print("== fuentes")
for r in c.execute("select id, kind, status, campaign_id, substr(origin,1,80), substr(coalesce(error,''),1,200), title, duration from sources order by id desc limit 8"):
    print(r)
print("== clips")
for r in c.execute("select status, count(*) from clips group by status"): print(r)
print("== trabajos")
for r in c.execute("select id, kind, status, substr(coalesce(last_error,''),-300), substr(coalesce(result,''),1,160) from jobs order by id desc limit 12"):
    print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 60
Remove-Item $f
