# Instagram: inicio de sesión unificado (config nueva de Meta, sin Página). Conserva la clave guardada.
$root = 'C:\Users\fenri\proyectos\clipforge'
Set-Location (Join-Path $root 'apps\dashboard')
& npm.cmd run build 2>&1 | Select-Object -Last 2
Set-Location (Join-Path $root 'engine')
& .\.venv\Scripts\python.exe -m pytest -q tests/test_oauth.py tests/test_instagram.py 2>&1 | Select-Object -Last 2
"== Reiniciar"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 15
"health: " + (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health').StatusCode
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$body = @{ client_id = '3808068232676949'; client_secret = ''; config_id = '994757396694008' } | ConvertTo-Json
try { "config: " + ((Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body 'http://127.0.0.1:8765/api/providers/instagram/client') | ConvertTo-Json -Compress) } catch { "config ERROR: $($_.Exception.Message)" }
try { $u = (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/oauth/instagram/start').url; "start: " + ($u -replace 'state=[^&]+','state=***') } catch { "start ERROR: $($_.Exception.Message)" }
