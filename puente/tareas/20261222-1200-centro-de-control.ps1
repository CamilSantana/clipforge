# v0.8.0: centro de control de cuentas (plataformas, Content Rewards / Clipeamos / las dos) y cola con carriles.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
# Copia de la base antes de que el motor nuevo le añada columnas (con el motor parado, incluye -wal y -shm).
$data = Join-Path $env:LOCALAPPDATA 'ClipForge'
$copia = Join-Path $data 'antes-v0.8.0'
New-Item -ItemType Directory -Force $copia | Out-Null
Copy-Item (Join-Path $data 'clipforge.db*') $copia -Force
"copia de la base: " + (Get-ChildItem $copia | Measure-Object).Count + " archivo(s)"
& .\.venv\Scripts\python.exe -m pytest -q tests/test_control.py tests/test_queue.py tests/test_board.py tests/test_autopilot.py tests/test_api.py 2>&1 | Select-Object -Last 3
Set-Location C:\Users\fenri\proyectos\clipforge\apps\dashboard
& npm.cmd run build 2>&1 | Select-Object -Last 1
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
$tok = (Get-Content (Join-Path $data 'session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try {
  $o = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/overview' -TimeoutSec 60
  "version {0} pausa={1} ensayo={2}" -f $o.version, $o.paused, $o.dry_run
  $b = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/accounts/board' -TimeoutSec 60
  foreach ($p in $b.summary.platforms) { "PLATAFORMA {0} on={1} lista={2} cuentas={3} trabajando={4}" -f $p.name, $p.on, $p.ready, $p.accounts, $p.working }
  foreach ($s in $b.summary.sources) { "WEB {0} on={1} cuentas={2} campanas={3} publicados={4}" -f $s.name, $s.on, $s.accounts, $s.campaigns, $s.published }
  foreach ($a in $b.accounts) { "{0} [{1}] {2} {3} {4} hoy {5}/{6} listos={7} | {8}" -f $a.handle, $a.topic, $a.works_for, $a.status, $a.state, $a.today, $a.cap, $a.ready_clips, $a.why }
} catch { "board ERROR $_" }
