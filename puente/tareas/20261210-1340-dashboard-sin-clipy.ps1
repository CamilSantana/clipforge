# Recompila el dashboard (sin Clipy, barras de desplazamiento nuevas).
Set-Location C:\Users\fenri\proyectos\clipforge\apps\dashboard
& npm.cmd run build 2>&1 | Select-Object -Last 3
