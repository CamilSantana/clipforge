# Solo lectura: ¿se subieron las primeras publicaciones de Mumford y se enviaron a CR?
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$f = Join-Path $env:TEMP 'cf-pubs.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
c.row_factory = sqlite3.Row
for r in c.execute("select * from publications order by id"): print(dict(r) | {"description": None, "video_path": None})
for r in c.execute("select id, kind, status, attempts, run_after, substr(coalesce(last_error,''),1,300) e, payload from jobs where kind in ('publish','cr_submit','verify_upload') order by id desc limit 10"): print(dict(r))
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 40
Remove-Item $f
Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log') -Tail 400 | Select-String -Pattern 'publish|cr_submit|ERROR|Traceback|youtube' | Select-Object -Last 25
