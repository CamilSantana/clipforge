# Instagram: rebote https local (puerto 8766) para el inicio de sesión de Meta + campo config_id.
$root = 'C:\Users\fenri\proyectos\clipforge'
Set-Location (Join-Path $root 'apps\dashboard')
& npm.cmd run build 2>&1 | Select-Object -Last 2
Set-Location (Join-Path $root 'engine')
& .\.venv\Scripts\python.exe -m pytest -q tests/test_oauth.py 2>&1 | Select-Object -Last 3
"== Reiniciar"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 15
"health: " + (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health').StatusCode
$t = Test-NetConnection -ComputerName 127.0.0.1 -Port 8766 -WarningAction SilentlyContinue
"https 8766 abierto: $($t.TcpTestSucceeded)"
Get-ChildItem (Join-Path $env:LOCALAPPDATA 'ClipForge\certs') -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name
