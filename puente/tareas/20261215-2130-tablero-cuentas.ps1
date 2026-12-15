# Tablero por cuenta y tema + "Trabajando" con detalle + clip listo antes de su hora.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
& .\.venv\Scripts\python.exe -m pytest -q tests/test_board.py tests/test_autopilot.py tests/test_queue.py tests/test_api.py 2>&1 | Select-Object -Last 1
Set-Location C:\Users\fenri\proyectos\clipforge\apps\dashboard
& npm.cmd run build 2>&1 | Select-Object -Last 1
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Start-ScheduledTask -TaskName ClipForge
Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR" }
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try {
  $b = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/accounts/board' -TimeoutSec 60
  foreach ($a in $b.accounts) {
    $n = if ($a.next) { "prox " + $a.next.at + " listo=" + $a.next.clip_ready } elseif ($a.next_window) { "ventana " + $a.next_window } else { "" }
    "{0} [{1}] {2} hoy {3}/{4} listos={5} camp={6} {7} | {8}" -f $a.handle, $a.topic, $a.state, $a.today, $a.cap, $a.ready_clips, (($a.campaigns | ForEach-Object { $_.name }) -join ','), $n, $a.why
  }
  foreach ($t in $b.topics) { "TEMA {0}: canales={1} camp={2} listos={3} -> {4}" -f $t.name, ($t.accounts -join ','), ($t.joined -join ','), $t.ready_clips, $t.note }
  foreach ($al in $b.alerts) { "ALERTA $al" }
} catch { "board ERROR $_" }
try {
  $act = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/activity/now' -TimeoutSec 30
  foreach ($r in $act.running) { "AHORA " + $r.text }
  foreach ($q in $act.queued) { "COLA {0} {1}" -f $q.count, $q.text }
  "SIGUIENTE " + $act.next
} catch { "activity ERROR $_" }
