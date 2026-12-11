# Solo campañas de clipping (UGC fuera), relee textos obligatorios y explora el formulario "Enviar clip".
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
"== tests"
& .\.venv\Scripts\python.exe -m pytest -q tests/test_campaigns.py tests/test_campaigns_sync_rules.py tests/test_cr_submitter.py 2>&1 | Select-Object -Last 3
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 20
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
"== sync"
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/campaigns/sync' -TimeoutSec 60) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
Start-Sleep 90
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
"== excluidas"
$all | Where-Object { $_.status -eq 'excluded' } | ForEach-Object { "$($_.id) $($_.name) joined=$($_.joined)" }
"== activas CR: " + ($all | Where-Object { $_.source -eq 'contentrewards' -and $_.status -eq 'active' }).Count
"== releer textos"
foreach ($c in $all) {
  if (-not $c.rules -or -not $c.rules.required_text -or $c.rules.required_text.Count -eq 0) { continue }
  $full = Invoke-RestMethod -Headers $h "http://127.0.0.1:8765/api/campaigns/$($c.id)"
  if (-not $full.brief) { continue }
  $body = @{ brief = $full.brief } | ConvertTo-Json
  try { $r = Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body "http://127.0.0.1:8765/api/campaigns/$($c.id)/brief" -TimeoutSec 180; "$($c.id): textos=" + (($r.rules.required_text) -join ' | ') } catch { "$($c.id) ERROR: $($_.Exception.Message)" }
}
"== formulario Enviar clip (solo mirar, no envía nada)"
$u = 'https://contentrewards.com/c/campaigns/6e8cb2c6-7724-44a4-83da-66697acb20af'
$body = @{ url = $u; click_text = 'Enviar clip' } | ConvertTo-Json
try { (Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body 'http://127.0.0.1:8765/api/cr/explore' -TimeoutSec 120) | Select-Object url, buttons, inputs, dialogs, logged_in | ConvertTo-Json -Depth 5 } catch { "ERROR: $($_.Exception.Message)" }
