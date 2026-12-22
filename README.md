# ClipForge

App que busca campañas, crea clips y los publica sola en YouTube e Instagram.
Corre siempre en Fenrir; el móvil solo sirve para ver.

Plan completo: https://claude.ai/artifact/75pm14et6rccVNjWjnovSB

## Estado: fase 1 (base)

| Parte | Estado |
|---|---|
| Motor local (FastAPI) en 127.0.0.1:8765 | Listo |
| Tokens cifrados (AES-256-GCM, clave protegida con DPAPI) | Listo |
| Llave por dispositivo; el móvil es de solo ver | Listo |
| Registro de auditoría encadenado | Listo |
| Cola de trabajos con reintentos, recuperación tras apagón y GPU de uno en uno | Listo |
| Modo ensayo (activado por defecto) | Listo |
| Conexión OAuth de YouTube e Instagram | Listo, falta crear las apps en Google y Meta |
| Subida reanudable a YouTube | Listo |
| Publicación en Instagram | Lista vía Cloudflare R2 (falta que conectes R2 y la app de Meta) |
| Dashboard SvelteKit con Clipy | Listo |
| Respaldo diario cifrado | Listo (local; R2 después) |
| Avisos por Telegram | Listo, falta crear el bot |

## Fase 2: motor de clips + inspector de formato (v0.2.0)

| Parte | Estado |
|---|---|
| Fuentes: archivos de la carpeta `inbox` o enlaces https directos (Drive, Dropbox, campaña) | Listo |
| Transcripción Whisper large-v3-turbo con marcas por palabra (GPU, cae a CPU si falla) | Listo |
| Señales por segundo: volumen, picos, cortes de escena, ritmo de habla, frases gancho, risas | Listo |
| Fórmula viral (z-scores) + recorte a frases completas | Listo |
| Títulos y re-ranking con Qwen3 8B en Ollama (opcional) | Listo |
| Editor: plantillas blur / fill / split, subtítulos palabra a palabra, gancho adelantado, quitar silencios, -14 LUFS, portada | Listo |
| Inspector de 5 capas, corrige 2 veces o descarta y avisa | Listo (capa 5 tras subir: fase 4) |
| Dashboard: importar video, pipeline con clips, pantalla de clip con video, puntaje e inspector | Listo |
| Mapa de calor de Twitch y limpiador de música (Demucs) | Pendiente: necesitan la API de Twitch y PyTorch |

## Fase 3: campañas y tendencias (v0.3.0)

| Parte | Estado |
|---|---|
| Radar de campañas: ganancia esperada por clip (CPM, vistas mínimas, máximo por clip, tus vistas reales) | Listo |
| Carrera de presupuesto: ritmo de gasto y horas hasta que se acaba | Listo |
| Clipeamos: conexión oficial al MCP de solo lectura (OAuth + PKCE, registro automático) y sincronización cada 30 min | Listo, falta probar con tu cuenta |
| Content Rewards: no tiene API; se añade a mano pegando el brief | Listo (manual) |
| Lector de briefs (reglas + Qwen3) y vigilante de cambios con aviso | Listo |
| Cumplidor de reglas: añade texto, hashtags y menciones obligatorios; bloquea si no cumple | Listo |
| Aprende de rechazos (ajusta reglas de la campaña) | Listo |
| Radar de tendencias con la API oficial de YouTube y ADN de estilo con exploración 80/20 | Listo, necesita una cuenta de YouTube conectada |

## Fase 4: autopiloto (v0.4.0)

| Parte | Estado |
|---|---|
| Asignador de cupos: mejor clip × campaña por cuenta según valor esperado | Listo |
| Hora de oro (12–14 y 18–22 hora de la audiencia), ritmo seguro y calentamiento de cuentas nuevas | Listo |
| Doble apuesta (clips ≥ 85 en dos cuentas con título distinto) y reciclaje de candidatos | Listo |
| Freno automático con aviso, cancelar publicaciones programadas | Listo |
| Capa 5 del inspector: verificación tras subir a YouTube | Listo |

## Instagram vía R2 (v0.6.0)

1. Crea un bucket privado en Cloudflare R2 y un token de API con permiso "Object Read & Write" solo para ese bucket.
2. En Ajustes → Almacén para Instagram pega Account ID, bucket, Access Key y Secret (se guardan cifrados en la bóveda).
3. El publicador sube el clip, crea el contenedor de Reels con la URL firmada, espera FINISHED, publica y borra el objeto.

## Fase 5: aprendizaje y pagos (v0.5.0)

| Parte | Estado |
|---|---|
| Métricas a 1 h, 24 h, 72 h y 7 días (YouTube Data + Analytics: vistas y retención) | Listo |
| Aprendizaje: ADN de estilo con resultados propios + modelo logístico que ajusta pesos (desde 30 ejemplos) | Listo |
| Versión en inglés de los mejores clips (subtítulos traducidos, voz original) para cuentas en inglés | Listo, necesita Qwen3 |
| Ganancia estimada por campaña/cuenta, termómetro de la IA, libro de jugadas, informe semanal por Telegram | Listo |
| Instagram (publicar, Trial Reels) | Listo en v0.6.0: el clip sube a R2 con enlace firmado de 1 h, se publica el Reel y se borra de R2 |
| Cobros reales desde Clipeamos (herramienta de ganancias del MCP) | Pendiente: ver nombres reales de sus herramientas |

Uso: deja un video tuyo o de la campaña en `%LOCALAPPDATA%\ClipForge\inbox`, entra en
Pipeline → Nuevo video → Sacar clips. Los modelos de IA se guardan en `clipforge\models`.
No se descargan videos de YouTube, Twitch, Kick, TikTok ni Instagram (sus condiciones lo prohíben).

## Centro de control de cuentas (v0.8.0)

Pantalla **Cuentas** del dashboard. Hay dos niveles y manda siempre el más restrictivo:

- **Interruptores generales**: subir o no a YouTube e Instagram, y trabajar o no para Content Rewards y Clipeamos.
- **Por cuenta**: Content Rewards, Clipeamos o las dos a la vez; pausa, clips al día, espera, tema, idioma,
  autopiloto, reconectar y desconectar. Se pueden cambiar varias cuentas de una vez.

Al cambiar algo, las subidas programadas que ya no encajan se sueltan y su clip vuelve a estar libre. El control
se comprueba otra vez en el momento de subir, así que nada sale por una cuenta pausada. Las cuentas que ya
existían empiezan en "Las dos".

| Mejora del motor | Qué cambia |
|---|---|
| Cola con carriles (GPU, CPU, red) | Una transcripción larga ya no retrasa las subidas ni la entrega de 30 min a Content Rewards |
| Trabajos a futuro | Ya no tapan a los que tocan ahora |
| Subida interrumpida | Antes de repetirla se busca el video en el canal, para no publicarlo dos veces |
| Permiso caducado | Se para solo esa cuenta, se avisa una vez y sus clips quedan libres |
| Subidas atrasadas más de 2 h (PC apagado) | Se reprograman; no salen todas de golpe |
| Freno automático | Cuenta solo fallos recientes; cancelar no es un fallo |
| Pausa general | Se conserva al reiniciar |
| Clipeamos | Su conexión es de solo lectura: cada clip publicado queda en "Por entregar" con su enlace y se avisa |

## Instalar en Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts\instalar.ps1
```

Instala Python 3.12, Node LTS y FFmpeg si faltan, prueba el motor, compila el dashboard
y crea la tarea "ClipForge" que arranca al iniciar sesión y se reinicia si se cae.

## Desarrollo

```bash
cd engine && python -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/pytest
cd apps/dashboard && npm ci && npm run dev   # proxy a la API en 127.0.0.1:8765
```

## Configuración (variables de entorno)

| Variable | Por defecto | Para qué |
|---|---|---|
| `CLIPFORGE_DRY_RUN` | `true` | `false` para publicar de verdad |
| `CLIPFORGE_DATA_DIR` | `%LOCALAPPDATA%\ClipForge` | Base de datos, llaves, videos, respaldos |
| `CLIPFORGE_PORT` | `8765` | Puerto local |
| `CLIPFORGE_ALLOWED_HOSTS` | `["127.0.0.1","localhost"]` | Añadir el nombre de Tailscale para el móvil |

## Ver desde el móvil

1. Instala Tailscale en Fenrir y en el móvil con la misma cuenta.
2. En Fenrir: `tailscale serve --bg 8765` y añade el nombre `fenrir.<tu-red>.ts.net` a `CLIPFORGE_ALLOWED_HOSTS`.
3. En el dashboard, Dispositivos → "Crear acceso de solo ver" y pega esa llave en el móvil.
