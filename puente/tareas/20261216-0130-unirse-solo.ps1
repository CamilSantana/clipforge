# ClipForge se une sola a campañas que encajan (autorizado por limo 15-dic). Despliega, muestra candidatas y lanza una pasada.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_autojoin.py tests/test_campaigns_sync_rules.py tests/test_cr_submitter.py tests/test_api.py 2>&1 | Select-Object -Last 1
$f = Join-Path $env:TEMP 'cf-aj.py'
@'
from clipforge.config import Settings
from clipforge.state import AppState
from clipforge.campaigns.autojoin import candidates
st = AppState.build(Settings())
for d in candidates(st)[:25]:
    print("OK " if d["ok"] else "NO ", d["topic"], d["bucket"], f"${d['cpm']}", d["name"][:55], "|", d["left"], "|", "; ".join(d["why_not"])[:120], "|", d["tasks"][:2])
'@ | Set-Content -Encoding UTF8 $f
& .\.venv\Scripts\python.exe $f 2>&1 | Select-Object -Last 30
Remove-Item $f
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 30
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
