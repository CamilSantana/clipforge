# Despliega: texto en pantalla solo de las frases de ejemplo del brief, títulos sin IA en modo música; rehace clips de Mumford.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_clips.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-req3.py'
@'
import os, sqlite3, json
from pathlib import Path
from datetime import datetime, timezone
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')
n = c.execute("update clips set status='discarded' where status!='published' and source_id in (select id from sources where campaign_id=40)").rowcount
c.execute("delete from jobs where status='queued' and kind in ('render','inspect','rank')")
ids = [r[0] for r in c.execute("select id from sources where campaign_id=40 and path is not null")]
for sid in ids:
    c.execute("insert into jobs (kind, resource, payload, status, priority, attempts, max_attempts, run_after, created_at) values ('analyze','cpu',?, 'queued', 100, 0, 3, ?, ?)", (json.dumps({"source_id": sid}), now, now))
c.commit(); print("clips descartados", n, "reanalizando", ids)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 540
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
for r in c.execute("select id, source_id, status, round(start,1), round(end,1), substr(title,1,110), substr(coalesce(json_extract(score_detail,'$.screen_text'),''),1,90) from clips where status!='discarded' order by id"):
    print(r)
print("== trabajos")
for r in c.execute("select id, kind, status, substr(coalesce(last_error,''),-200), substr(coalesce(result,''),1,120) from jobs order by id desc limit 10"):
    print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 60
Remove-Item $f
