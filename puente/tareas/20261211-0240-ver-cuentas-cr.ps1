# Ver (solo lectura) las cuentas vinculadas en Content Rewards con la sesión de ClipForge.
Set-Location C:\Users\fenri\proyectos\clipforge\engine
$probe = @'
import asyncio
from clipforge.config import Settings
from clipforge.campaigns.cr_submitter import read_campaign
s = Settings()
for url in ("https://contentrewards.com/c/settings", "https://contentrewards.com/c/settings/accounts"):
    try:
        r = asyncio.run(read_campaign(s.data_dir, url))
        print("==", url)
        print(r["text"][:1500].replace("\n", " | "))
    except Exception as e:
        print("==", url, "ERROR", type(e).__name__, str(e)[:200])
'@
$probe | & .\.venv\Scripts\python.exe - 2>&1 | Select-Object -Last 10
