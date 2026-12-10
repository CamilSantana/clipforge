# Reinicia ClipForge para aplicar keep_alive de la IA.
Stop-ScheduledTask -TaskName ClipForge; Start-Sleep 4; Start-ScheduledTask -TaskName ClipForge; "reiniciado"
