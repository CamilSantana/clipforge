# Enviador de Content Rewards: instala Playwright (usa el Edge instalado), despliega y abre la ventana de inicio de sesión.
$root = 'C:\Users\fenri\proyectos\clipforge'
Set-Location (Join-Path $root 'engine')
& .\.venv\Scripts\python.exe -m pip install -q -e ".[browser]" 2>&1 | Select-Object -Last 3
& .\.venv\Scripts\python.exe -c "import playwright; print('playwright', playwright.__version__)"
& .\.venv\Scripts\python.exe -m pytest -q tests/test_cr_submitter.py tests/test_autopilot.py 2>&1 | Select-Object -Last 2
Set-Location (Join-Path $root 'apps\dashboard')
& npm.cmd run build 2>&1 | Select-Object -Last 1
"== Reiniciar"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 20
"health: " + (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health').StatusCode
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { "login: " + ((Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/login') | ConvertTo-Json -Compress) } catch { "login ERROR: $($_.Exception.Message)" }
Start-Sleep 10
try { "status: " + ((Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/cr/status') | ConvertTo-Json -Compress) } catch { "status ERROR: $($_.Exception.Message)" }
Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log') -Tail 200 | Select-String -Pattern 'cr_submitter|playwright|cr\.login|Traceback|Error' | Select-Object -Last 10 | ForEach-Object { $_.Line }
