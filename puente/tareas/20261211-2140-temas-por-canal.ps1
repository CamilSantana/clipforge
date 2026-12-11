# Despliega temas por canal (cada canal solo recibe campañas de su tema) y lista canales y temas de campañas.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_topics.py tests/test_autopilot.py tests/test_campaigns.py tests/test_clips.py 2>&1 | Select-Object -Last 1
Set-Location C:\Users\fenri\proyectos\clipforge\apps\dashboard
& npm.cmd run build 2>&1 | Select-Object -Last 1
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/campaigns/sync' -TimeoutSec 60 | Out-Null } catch { "sync ERROR: $($_.Exception.Message)" }
Start-Sleep 120
$f = Join-Path $env:TEMP 'cf-topics.py'
@'
import sqlite3, os
from pathlib import Path
c = sqlite3.connect(Path(os.environ['LOCALAPPDATA']) / 'ClipForge' / 'clipforge.db')
print("== cuentas")
for r in c.execute("select id, platform, handle, language, topic, status from accounts order by id"): print(r)
print("== temas de campañas activas")
for r in c.execute("select topic, count(*) from campaigns where status='active' group by topic"): print(r)
for r in c.execute("select id, topic, joined, substr(name,1,60) from campaigns where joined=1 or id in (50,47,56)"): print(r)

'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -First 60
Remove-Item $f
