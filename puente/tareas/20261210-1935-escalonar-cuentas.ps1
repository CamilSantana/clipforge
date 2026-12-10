# Autopiloto: escalona las publicaciones entre cuentas (>= 6 min por plataforma + minuto propio por cuenta).
$root = 'C:\Users\fenri\proyectos\clipforge'
Set-Location (Join-Path $root 'engine')
& .\.venv\Scripts\python.exe -m pytest -q tests/test_autopilot.py 2>&1 | Select-Object -Last 2
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 15
"health: " + (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health').StatusCode
