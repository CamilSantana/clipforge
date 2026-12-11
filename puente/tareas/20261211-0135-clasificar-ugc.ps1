# Clasificador clipping/UGC por el texto de la campaña (CR no marca el tipo).
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
& .\.venv\Scripts\python.exe -m pytest -q tests/test_campaigns.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/campaigns/sync' -TimeoutSec 60 | Out-Null } catch { "sync ERROR: $($_.Exception.Message)" }
Start-Sleep 90
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
"== excluidas"
$all | Where-Object { $_.status -eq 'excluded' } | ForEach-Object { "$($_.id) $($_.name)" }
"== top activas"
$all | Where-Object { $_.status -eq 'active' } | Select-Object -First 6 | ForEach-Object { "$($_.id) $($_.name) $($_.rank.expected_per_clip)" }
