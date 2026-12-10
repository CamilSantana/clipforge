# v0.7.0: lector de Clipeamos arreglado + Content Rewards por defecto. Recompila, reinicia y sincroniza.
$root = 'C:\Users\fenri\proyectos\clipforge'
Set-Location (Join-Path $root 'apps\dashboard')
& npm.cmd run build 2>&1 | Select-Object -Last 2
Set-Location (Join-Path $root 'engine')
& .\.venv\Scripts\python.exe -m pip install -q -e '.[dev,ai]' 2>&1 | Select-Object -Last 2
& .\.venv\Scripts\python.exe -m pytest -q tests/test_campaigns.py 2>&1 | Select-Object -Last 3
"== Reiniciar"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 15
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
$job = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8765/api/campaigns/sync' -Headers $h
"job $($job.job_id)"
for ($i = 0; $i -lt 90; $i++) {
    Start-Sleep 4
    $j = (Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/jobs?limit=50' -Headers $h) | Where-Object { $_.id -eq $job.job_id }
    if ($j.status -in @('done', 'failed', 'dead')) { break }
}
"estado: $($j.status) error: $($j.last_error)"
$j.result | ConvertTo-Json -Depth 5
$c = Invoke-RestMethod -Uri 'http://127.0.0.1:8765/api/campaigns' -Headers $h
"campañas: $($c.campaigns.Count)"
$c.campaigns | Select-Object -First 12 | ForEach-Object { "$($_.source) | $($_.name) | $($_.status)" }
$tok = $null
