# Enviador CR: explora las campañas marcadas como unidas (página y botón Submit) para aprender el formulario.
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$all = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns'
foreach ($c in ($all | Where-Object { $_.joined -and $_.source -eq 'contentrewards' })) {
  $u = if ($c.url) { $c.url } else { "https://contentrewards.com/c/campaigns/$($c.external_id)" }
  "== campaña $($c.id) $($c.name) -> $u"
  foreach ($click in @($null, 'Submit')) {
    $body = @{ url = $u; click_text = $click } | ConvertTo-Json
    "-- click: $click"
    try { (Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body 'http://127.0.0.1:8765/api/cr/explore' -TimeoutSec 120) | ConvertTo-Json -Depth 5 } catch { "ERROR: $($_.Exception.Message)" }
  }
}
