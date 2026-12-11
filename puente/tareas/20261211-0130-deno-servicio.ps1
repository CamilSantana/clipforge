# Deno visible para el servicio aunque arranque con PATH viejo; prueba de lectura con la ruta explícita.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; Start-Sleep 15
$probe = @'
from clipforge.clips import platform
print("runtime:", platform._js_runtime())
d = platform.extract("https://www.youtube.com/watch?v=twOq2I0wT7k")
print("ok:", d.get("channel"), d.get("upload_date"), d.get("live_status"))
'@
$env:Path = 'C:\Windows\System32'
$probe | & .\.venv\Scripts\python.exe - 2>&1 | Select-Object -Last 4
