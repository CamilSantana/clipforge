# limo autorizó (tarjeta 2026-12-11 04:02Z) marcar "He leído los requisitos y acepto" en cada envío a Content Rewards.
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
Start-Sleep 30
try { (Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body '{"accept_requirements": true}' 'http://127.0.0.1:8765/api/cr/consent' -TimeoutSec 30) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
