# Solo lectura: qué muestra "Mis campañas" de Content Rewards (para comprobar a cuáles se unió limo).
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$f = Join-Path $env:TEMP 'cf-probe-cr.py'
@'
import asyncio, os
from pathlib import Path
from clipforge.campaigns import cr_submitter as cr
d = Path(os.environ['LOCALAPPDATA']) / 'ClipForge'
t = asyncio.run(cr.my_campaigns_text(d))
print('largo', len(t))
print(t[:2500])

'@ | Set-Content -Encoding UTF8 $f
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 80
Remove-Item $f
"edge cr-browser abiertos: " + (Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object).Count
Start-ScheduledTask -TaskName ClipForge
