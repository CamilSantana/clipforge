# Genera el enlace de inicio de sesión de Instagram (state de un solo uso, 10 min) para abrirlo en el navegador de Claude.
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$u = (Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/oauth/instagram/start').url
"generado: " + (Get-Date -Format o)
$u
