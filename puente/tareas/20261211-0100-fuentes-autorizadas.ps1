# Fuentes autorizadas por el brief (canales/directos de YouTube, Twitch, Kick con fechas): yt-dlp + Deno.
$root = 'C:\Users\fenri\proyectos\clipforge'
Set-Location (Join-Path $root 'engine')
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4
"== deno"
$deno = Get-Command deno -ErrorAction SilentlyContinue
if (-not $deno) {
  winget install --id DenoLand.Deno -e --scope user --silent --accept-package-agreements --accept-source-agreements 2>&1 | Select-Object -Last 3
  $env:Path = [Environment]::GetEnvironmentVariable('Path','User') + ';' + [Environment]::GetEnvironmentVariable('Path','Machine')
}
try { & deno --version | Select-Object -First 1 } catch { "deno no disponible: $($_.Exception.Message)" }
"== yt-dlp"
& .\.venv\Scripts\python.exe -m pip install -q "yt-dlp[default]>=2026.1" 2>&1 | Select-Object -Last 3
& .\.venv\Scripts\python.exe -m yt_dlp --version
"== tests"
& .\.venv\Scripts\python.exe -m pytest -q tests/test_platform_sources.py tests/test_campaigns.py tests/test_campaigns_sync_rules.py 2>&1 | Select-Object -Last 3
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
$tok = (Get-Content (Join-Path $env:LOCALAPPDATA 'ClipForge\session.token') -Raw).Trim()
$h = @{ Authorization = "Bearer $tok" }
try { Invoke-RestMethod -Method Post -Headers $h 'http://127.0.0.1:8765/api/campaigns/sync' -TimeoutSec 60 | Out-Null } catch { "sync ERROR: $($_.Exception.Message)" }
Start-Sleep 120
"== campañas con fuentes autorizadas"
$all = (Invoke-RestMethod -Headers $h 'http://127.0.0.1:8765/api/campaigns').campaigns
foreach ($c in $all) {
  $r = $c.rules
  if ($r -and (($r.source_channels -and $r.source_channels.Count) -or $r.source_from)) {
    "$($c.id) [$($c.source)] joined=$($c.joined) $($c.name) | canales=" + (($r.source_channels) -join ', ') + " | fechas=$($r.source_from)..$($r.source_to)"
  }
}
"== prueba de lectura (sin descargar)"
$probe = @'
from clipforge.clips import platform
try:
    d = platform.extract("https://www.youtube.com/@YouTube/videos", flat=True, limit=2)
    print("youtube ok:", len(d.get("entries") or []), "entradas")
except Exception as e:
    print("youtube ERROR:", str(e)[:300])
'@
$probe | & .\.venv\Scripts\python.exe - 2>&1 | Select-Object -Last 3
