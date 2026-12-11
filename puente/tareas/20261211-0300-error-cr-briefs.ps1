# Diagnóstico: por qué falla el trabajo cr_briefs (leer campañas unidas). Solo lectura + reencolar.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$db = Join-Path $env:LOCALAPPDATA 'ClipForge\clipforge.db'
$py = @"
import sqlite3, sys
c = sqlite3.connect(sys.argv[1])
for r in c.execute("select id, status, attempts, substr(coalesce(last_error,''),1,3000) from jobs where kind='cr_briefs' order by id desc limit 2"):
    print(r[0], r[1], r[2]); print(r[3]); print('---')
"@
& .\.venv\Scripts\python.exe -c $py $db
"== log del motor (cr_briefs / errores)"
$log = Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log'
Get-Content $log -Tail 4000 | Select-String -Pattern 'cr_briefs|Traceback|Error|error' -Context 0,6 | Select-Object -Last 12 | ForEach-Object { $_.ToString() }
"== edge cr-browser abiertos: " + (Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object).Count
"== prueba directa fuera del servidor"
$py2 = @"
import asyncio, os
from pathlib import Path
from clipforge.campaigns import cr_submitter as cr
d = Path(os.environ['LOCALAPPDATA']) / 'ClipForge'
try:
    t = asyncio.run(cr.my_campaigns_text(d))
    print('OK mis campanas', len(t)); print(t[:1500])
except Exception as e:
    import traceback; traceback.print_exc()
"@
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -c $py2 2>&1 | Select-Object -Last 40
Start-ScheduledTask -TaskName ClipForge
