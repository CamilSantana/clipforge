# La alerta roja solo cuenta fallos recientes (filtrado en Python).
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_queue.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-open.py'
@'
from clipforge.config import Settings
from clipforge.state import AppState
st = AppState.build(Settings())
for j in st.queue.open_failures():
    print("ABIERTO", j.id, j.kind, j.created_at, j.finished_at, (j.last_error or "")[:150])
print("stats", st.queue.stats())
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 15
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
