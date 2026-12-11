# Enviador CR: explora con la sesión de limo la página de campañas (botones, campos, enlaces; sin datos personales).
$root = 'C:\Users\fenri\proyectos\clipforge'
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 20
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
foreach ($u in @('https://contentrewards.com/c/discover', 'https://contentrewards.com/c')) {
  "== $u"
  $body = @{ url = $u } | ConvertTo-Json
  try { (Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body $body 'http://127.0.0.1:8765/api/cr/explore' -TimeoutSec 120) | ConvertTo-Json -Depth 5 } catch { "ERROR: $($_.Exception.Message)" }
}
