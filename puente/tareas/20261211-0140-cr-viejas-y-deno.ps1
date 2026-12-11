# Campañas CR que ya no salen en el directorio: se reclasifican o terminan. Ruta de Deno.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
"deno en: " + ((Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet" -Recurse -Filter deno.exe -ErrorAction SilentlyContinue | Select-Object -First 3 | ForEach-Object FullName) -join ' ; ')
$env:Path = 'C:\Windows\System32'
"from clipforge.clips import platform; print('runtime:', platform._js_runtime())" | & .\.venv\Scripts\python.exe - 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/campaigns/sync' -TimeoutSec 60 | Out-Null } catch { "sync ERROR: $($_.Exception.Message)" }
Start-Sleep 90
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
"== top activas"
$all | Where-Object { $_.status -eq 'active' } | Select-Object -First 8 | ForEach-Object { "$($_.id) [$($_.source)] $($_.name) $($_.rank.expected_per_clip)" }
"== excluidas: " + ($all | Where-Object { $_.status -eq 'excluded' }).Count + "  terminadas: " + ($all | Where-Object { $_.status -eq 'ended' }).Count
