# Solo lectura: por qué falló importar el material de Samsung y qué ids hay en Mis campañas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-probe-cr3.py'
@'
import asyncio, os, sqlite3, json
from pathlib import Path
d = Path(os.environ['LOCALAPPDATA']) / 'ClipForge'
c = sqlite3.connect(d / 'clipforge.db')
print("== fuente 1"); print(list(c.execute("select id, kind, status, campaign_id, substr(origin,1,200), substr(coalesce(error,''),1,800) from sources order by id desc limit 3")))
print("== job 251"); print(list(c.execute("select id, kind, substr(payload,1,300), substr(coalesce(last_error,''),-1200) from jobs where kind='source_import' order by id desc limit 1")))
print("== brief samsung")
b = c.execute("select brief_text from campaigns where id=30").fetchone()[0] or ''
print(len(b)); print(b[:3000])
from clipforge.campaigns import cr_submitter as cr
r = asyncio.run(cr.my_campaigns_text(d))
print("== ids mis campañas", r.get("ids"))

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 120
Remove-Item $f
