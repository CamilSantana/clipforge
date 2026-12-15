# Dashboard: las campañas de cada cuenta llevan a la campaña (y a sus tareas manuales).
Set-Location C:\Users\fenri\proyectos\clipforge\apps\dashboard
& npm.cmd run build 2>&1 | Select-Object -Last 1
