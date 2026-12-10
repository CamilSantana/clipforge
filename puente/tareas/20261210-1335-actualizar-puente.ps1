# Actualiza la copia instalada de Puente (registra bien el código de salida de cada tarea).
Copy-Item 'C:\Users\fenri\proyectos\clipforge\puente\Puente.ps1' (Join-Path $env:LOCALAPPDATA 'Puente\Puente.ps1') -Force
"Puente actualizado"
