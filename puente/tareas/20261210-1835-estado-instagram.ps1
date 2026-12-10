# Estado: ¿credenciales de Meta guardadas? ¿cuentas conectadas? (sin mostrar secretos)
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$o = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/overview'
"setup: " + ($o.setup | ConvertTo-Json -Compress)
"cuentas: " + $o.accounts
$a = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/accounts'
$a | ForEach-Object { "- " + $_.platform + " | " + $_.display_name + " | " + $_.status }
"== log (instagram/oauth, últimas 15)"
Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log') -Tail 400 | Select-String -Pattern 'instagram|oauth' | Select-Object -Last 15 | ForEach-Object { ($_.Line -replace '(code|access_token|token|secret)=[^&\s]+', '$1=***') }
