# ClipForge detecta sola las campañas a las que limo se une en CR (cada hora) y lee su material.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
& .\.venv\Scripts\python.exe -m pytest -q tests/test_manual_rules.py tests/test_cr_submitter.py tests/test_campaigns.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
"== detectar unidas"
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 300) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
