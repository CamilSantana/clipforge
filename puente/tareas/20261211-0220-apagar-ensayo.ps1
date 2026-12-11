# limo eligió "Sí, apágalo ya" (tarjeta 2026-12-11 05:12Z): modo real. Para volver a ensayo: poner la variable en true.
[Environment]::SetEnvironmentVariable('CLIPFORGE_DRY_RUN', 'false', 'User')
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$o = Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/overview'
"dry_run=$($o.dry_run) paused=$($o.paused) version=$($o.version)"
