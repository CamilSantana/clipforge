# Despliega: ClipForge sin ventanas de terminal (CREATE_NO_WINDOW para ffmpeg, yt-dlp, deno...).
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 5
& .\.venv\Scripts\python.exe -m pytest -q tests/test_quiet.py tests/test_clips.py 2>&1 | Select-Object -Last 1
Start-ScheduledTask -TaskName ClipForge; Start-Sleep 25
try { (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health' -TimeoutSec 20).StatusCode } catch { "health ERROR: $($_.Exception.Message)" }
"== tareas programadas que no son de Microsoft y abren consola"
Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' -and $_.State -ne 'Disabled' } | ForEach-Object {
  foreach ($a in $_.Actions) { "{0} | {1} {2}" -f $_.TaskName, $a.Execute, $a.Arguments }
}
