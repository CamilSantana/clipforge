# Despliega modo música (actuaciones sin voz) con texto en pantalla del brief; reintenta los videos de Mumford.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_clips.py tests/test_manual_rules.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-req2.py'
@'
import os, sqlite3, json
from pathlib import Path
from datetime import datetime, timezone
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')
ids = [r[0] for r in c.execute("select id from sources where campaign_id=40 and status='failed' and path is not null")]
for sid in ids:
    c.execute("update sources set status='imported', error=null where id=?", (sid,))
    c.execute("insert into jobs (kind, resource, payload, status, priority, attempts, max_attempts, run_after, created_at) values ('transcribe','gpu',?, 'queued', 100, 0, 3, ?, ?)", (json.dumps({"source_id": sid}), now, now))
c.commit(); print("reintentando", ids)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 540
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
print("== fuentes")
for r in c.execute("select id, status, substr(coalesce(error,''),1,120), duration from sources where campaign_id=40 order by id"):
    print(r)
print("== clips")
for r in c.execute("select id, source_id, status, round(start,1), round(end,1), score, substr(title,1,100), substr(coalesce(json_extract(score_detail,'$.screen_text'),''),1,80) from clips order by id"):
    print(r)
print("== trabajos")
for r in c.execute("select id, kind, status, substr(coalesce(last_error,''),-250), substr(coalesce(result,''),1,140) from jobs order by id desc limit 16"):
    print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 70
Remove-Item $f
