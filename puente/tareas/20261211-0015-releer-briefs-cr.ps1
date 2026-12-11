# Corrige "textos obligatorios" inventados: relee los briefs de las campañas con la regla nueva.
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 20
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$all = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns'
$n = 0
foreach ($c in $all) {
  $full = Invoke-RestMethod -Headers $h "http://127.0.0.1:8765/api/campaigns/$($c.id)"
  if (-not $full.brief) { continue }
  if (-not $full.rules -or -not $full.rules.required_text -or $full.rules.required_text.Count -eq 0) { continue }
  $body = @{ brief = $full.brief } | ConvertTo-Json
  try { $r = Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body "http://127.0.0.1:8765/api/campaigns/$($c.id)/brief" -TimeoutSec 180; $n++ ; "$($c.id): textos=" + (($r.rules.required_text) -join ' | ') } catch { "$($c.id) ERROR: $($_.Exception.Message)" }
}
"releidas: $n"
