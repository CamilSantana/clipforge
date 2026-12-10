# Dashboard: al elegir Meta (Instagram) se rellenan solos el identificador de la app y el de configuración.
$root = 'C:\Users\fenri\proyectos\clipforge'
Set-Location (Join-Path $root 'apps\dashboard')
& npm.cmd run build 2>&1 | Select-Object -Last 2
"health: " + (Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:8765/api/health').StatusCode
