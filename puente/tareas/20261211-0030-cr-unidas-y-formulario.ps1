# Enviador CR: detecta campañas unidas, explora la unida (página + botón Submit) y relee briefs con textos falsos.
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 20
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
"== sync-joined"
try { (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/cr/sync-joined' -TimeoutSec 120) | ConvertTo-Json -Compress } catch { "ERROR: $($_.Exception.Message)" }
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
foreach ($c in ($all | Where-Object { $_.joined -and $_.source -eq 'contentrewards' })) {
  $u = if ($c.url) { $c.url } else { "https://contentrewards.com/c/campaigns/$($c.external_id)" }
  "== campaña $($c.id) $($c.name) -> $u"
  foreach ($click in @($null, 'Submit')) {
    $body = @{ url = $u; click_text = $click } | ConvertTo-Json
    "-- click: $click"
    try { (Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body 'http://127.0.0.1:8765/api/cr/explore' -TimeoutSec 120) | Select-Object url, buttons, inputs, dialogs, logged_in | ConvertTo-Json -Depth 5 } catch { "ERROR: $($_.Exception.Message)" }
  }
}
"== releer briefs"
foreach ($c in $all) {
  if (-not $c.rules -or -not $c.rules.required_text -or $c.rules.required_text.Count -eq 0) { continue }
  $full = Invoke-RestMethod -Headers $h "http://127.0.0.1:8765/api/campaigns/$($c.id)"
  if (-not $full.brief) { continue }
  $body = @{ brief = $full.brief } | ConvertTo-Json
  try { $r = Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body "http://127.0.0.1:8765/api/campaigns/$($c.id)/brief" -TimeoutSec 180; "$($c.id): textos=" + (($r.rules.required_text) -join ' | ') } catch { "$($c.id) ERROR: $($_.Exception.Message)" }
}
