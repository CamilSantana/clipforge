# Solo lectura: brief completo de la campaña GTA unida.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
$f = Join-Path $env:TEMP 'cf-probe-gta.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
for r in c.execute("select id, name, platforms, cpm, brief_text, rules from campaigns where id=116"):
    for x in r: print(x); print('--')

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 150
Remove-Item $f
