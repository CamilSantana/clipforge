# Filtro UGC corregido (la categoría de CR es el tema, no el tipo) y casilla de requisitos con permiso.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
& .\.venv\Scripts\python.exe -m pytest -q tests/test_campaigns.py tests/test_cr_submitter.py tests/test_platform_sources.py 2>&1 | Select-Object -Last 2
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/campaigns/sync' -TimeoutSec 60 | Out-Null } catch { "sync ERROR: $($_.Exception.Message)" }
Start-Sleep 90
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
"== excluidas"
$all | Where-Object { $_.status -eq 'excluded' } | ForEach-Object { "$($_.id) $($_.name) joined=$($_.joined)" }
"== activas CR: " + ($all | Where-Object { $_.source -eq 'contentrewards' -and $_.status -eq 'active' }).Count
