# Solo pruebas: qué 2 pruebas fallan en Fenrir.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$env:PYTHONIOENCODING = "utf-8"
& .\.venv\Scripts\python.exe -m pytest -q -x --tb=short tests/test_queue.py tests/test_api.py 2>&1 | Select-Object -Last 40
