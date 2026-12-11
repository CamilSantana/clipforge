# limo eligió (tarjeta 05:42Z) pasar a inglés los 7 canales con nombre en inglés.
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$want = 'clipvaultdaily','clipwavedaily','cliprushdaily','clippeakdaily','clipsparkdaily','momenthunters','latenightcuts'
$accs = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/accounts'
foreach ($a in $accs) {
  $hd = ($a.handle -replace '^@','' -replace '-[a-z0-9]{3}$','').ToLower()
  if ($a.platform -eq 'youtube' -and $want -contains $hd) {
    try { Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Body '{"language":"en"}' "http://127.0.0.1:8765/api/accounts/$($a.id)/settings" | Out-Null; "en: $($a.id) $($a.handle)" } catch { "ERROR $($a.handle): $($_.Exception.Message)" }
  }
}
