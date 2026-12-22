# Auditoría de seguridad: fase 1

Referencia: OWASP Top 10 2021 y ASVS nivel 2. Fecha: 2026-12-10.

| Riesgo | Medida | Estado |
|---|---|---|
| A01 Control de acceso | Token por dispositivo (256 bits), solo se guarda su SHA-256; ámbitos admin/viewer; el móvil no puede actuar; revocación individual | Hecho |
| A01 Rutas | Videos solo dentro de `media/`; dashboard servido sin salir de su carpeta (pruebas de traversal) | Hecho |
| A02 Criptografía | AES-256-GCM con nonce aleatorio y contexto como AAD; clave maestra con DPAPI; respaldos cifrados con clave aparte | Hecho |
| A03 Inyección | ORM con parámetros; ffprobe con lista de argumentos y sin shell; HTML de OAuth escapado | Hecho |
| A04 Diseño | Modo ensayo por defecto; publicación real exige OAuth; cola con límites de reintento | Hecho |
| A05 Configuración | Solo escucha en 127.0.0.1 (validado); cabecera Host en lista blanca (DNS rebinding); sin /docs ni OpenAPI; CORS limitado; CSP con hashes; nosniff, no-store, DENY | Hecho |
| A07 Autenticación | OAuth 2.0 con PKCE S256 y `state` de un solo uso que caduca en 10 min; nunca se piden contraseñas | Hecho |
| A08 Integridad | Registro de auditoría encadenado con SHA-256; detecta cambios (prueba incluida) | Hecho |
| A09 Registro | Cada publicación, conexión, pausa y dispositivo queda registrado; secretos redactados | Hecho |
| A10 SSRF | Fuentes por enlace: solo https, sin credenciales en la URL, IP privadas/locales bloqueadas, cada redirección revalidada, tamaño máximo, archivo .part que se borra si falla (pruebas incluidas) | Hecho (fase 2) |
| A01 Medios | Vista previa de clips con enlaces firmados HMAC que caducan en 30 min (el `<video>` no envía la llave); rutas confinadas a `media/clips` | Hecho (fase 2) |
| A03 FFmpeg | Siempre con lista de argumentos; subtítulos ASS con llaves y barras neutralizadas; rutas relativas en un directorio temporal | Hecho (fase 2) |
| A07 Clipeamos | Cliente público OAuth 2.1 con PKCE S256, state de un solo uso, parámetro `resource`; tokens cifrados; solo herramientas de lectura | Hecho (fase 3) |
| A04 Briefs | El brief es texto ajeno: reglas por expresiones regulares + IA con esquema JSON y saneado (tamaños, formatos de hashtag) | Hecho (fase 3) |
| LLM | La transcripción se trata como datos; respuesta validada con esquema JSON; Ollama solo en 127.0.0.1 | Hecho (fase 2) |

| A01 Centro de control (v0.8.0) | Cambiar interruptores, cuentas y entregas exige ámbito admin; el móvil solo mira (pruebas incluidas) | Hecho |
| A04 Ajustes de cuenta (v0.8.0) | Campos desconocidos rechazados; cambios en grupo todo o nada; el control se revalida al subir | Hecho |
| A07 Desconectar (v0.8.0) | Borra de la bóveda los tokens de la cuenta y suelta sus subidas | Hecho |
| A08 Auditoría simultánea (v0.8.0) | El registro toma el bloqueo de escritura antes de leer el último hash, para que dos hilos no rompan la cadena | Hecho |

## Pendientes conocidos

- SSRF: entre la comprobación de DNS y la conexión hay una ventana (DNS rebinding); riesgo bajo porque el motor no tiene servicios internos expuestos además de Ollama, que solo acepta 127.0.0.1 y no se puede alcanzar por https.

- Facebook Login: confirmar que acepta PKCE y la redirección a 127.0.0.1 en modo desarrollo.
- Instagram (v0.6.0): credenciales R2 cifradas en la bóveda (AES-GCM + DPAPI), solo admin las escribe y nunca se devuelven; URL prefirmada SigV4 de 1 h; el objeto se borra tras publicar o fallar; bucket validado por regex.
- Fuera de Windows la clave maestra es un archivo 0600 (solo desarrollo); el dashboard lo indica.
- Límites de ritmo por cuenta: el campo `daily_cap` existe; se aplica en la fase 4 (autopiloto).
