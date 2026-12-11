# Diagnóstico: 500 en /api/cr/sync-joined.
$log = Join-Path $env:LOCALAPPDATA 'ClipForge\logs\engine.log'
$lines = Get-Content $log -Tail 3000
$idx = ($lines | Select-String -Pattern 'sync-joined|Traceback' | Select-Object -Last 3).LineNumber
foreach ($i in $idx) { "---- línea $i"; $lines[([Math]::Max(0,$i-2))..([Math]::Min($lines.Count-1,$i+45))] }
