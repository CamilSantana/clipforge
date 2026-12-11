# Diagnóstico 2 del 500 en sync-joined: solo la última traza, líneas útiles.
$log = Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log'
$lines = Get-Content $log -Tail 4000
$i = ($lines | Select-String -Pattern 'sync-joined HTTP/1.1" 500' | Select-Object -Last 1).LineNumber
$seg = $lines[([Math]::Max(0,$i-1))..([Math]::Min($lines.Count-1,$i+260))]
$seg | Where-Object { $_ -match 'clipforge\\clipforge|Error|error:|Exception|Browser logs|msedge|Traceback|^\S' -and $_ -notmatch 'site-packages\\(starlette|fastapi|uvicorn)' } | Select-Object -First 80 | ForEach-Object { $_.Substring(0, [Math]::Min(300, $_.Length)) }
"== procesos edge cr-browser"
Get-CimInstance Win32_Process -Filter "Name='msedge.exe'" | Where-Object { $_.CommandLine -like '*cr-browser*' } | Measure-Object | ForEach-Object Count
