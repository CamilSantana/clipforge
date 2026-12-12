# Solo lectura: estado de envíos a CR de todas las publicaciones + errores.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$f = Join-Path $env:TEMP 'cf-env2.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
for r in c.execute("select p.id, p.account_id, a.handle, p.campaign_id, p.status, p.url, p.cr_status, p.scheduled_at, p.published_at from publications p join accounts a on a.id=p.account_id order by p.id"): print(r)
for r in c.execute("select id, kind, status, attempts, run_after, payload, substr(coalesce(last_error,''),1,500) from jobs where kind in ('cr_submit','publish') order by id desc limit 15"): print(r)
for r in c.execute("select at, action, substr(detail,1,400) from audit_events where action like 'cr.%' order by id desc limit 10"): print(r)
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 60
Remove-Item $f
Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log') -Tail 1500 | Select-String -Pattern 'cr_submit|Trabajo .* fall|CRError|Content Rewards' -Context 0,3 | Select-Object -Last 15
