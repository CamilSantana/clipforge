# Reglas que no se cumplen solas al lado de las automáticas + casilla "Ya las hice" que desbloquea la campaña.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_autopilot.py tests/test_campaigns.py 2>&1 | Select-Object -Last 1
Set-Location C:\Users\fenri\proyectos\clipforge\apps\dashboard
& npm.cmd run build 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/campaigns/sync' -TimeoutSec 60 | Out-Null } catch { "sync ERROR: $($_.Exception.Message)" }
Start-Sleep 90
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
"== top activas y tareas para limo"
$all | Where-Object { $_.status -eq 'active' } | Select-Object -First 8 | ForEach-Object { "$($_.id) $($_.name) | pendiente=$($_.manual_pending) | " + (($_.manual_rules) -join ' / ') }
