# garmin-mcp

Servidor MCP **self-hosted** que le da a Claude (web, escritorio y móvil) acceso de **solo lectura** a **tus propios** datos de Garmin Connect, usando la [Garmin Connect Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api).

> Deja de mandarle capturas de pantalla de tus entrenamientos a Claude: pregúntale *"¿cómo salió mi trote de ayer?"* y que lea los datos directamente.

## ⚠️ Antes de empezar

- **Es para uso personal.** La Personal API está pensada para que cada usuario acceda a *sus propios* datos. Cada persona que use este repo debe crear **su propia clave** y correr **su propio servidor**. No expongas tus datos a terceros ni montes un servicio para otras personas: eso requiere aprobación de Garmin.
- **Lee los términos** que Garmin muestra al crear la clave.
- **Solo lectura.** La clave personal no puede enviar entrenamientos ni rutas al reloj.
- Este proyecto no está afiliado a Garmin ni a Anthropic.

## Qué expone

| Tool | Qué devuelve |
|---|---|
| `list_activities` | Actividades en un rango de fechas: id, tipo, distancia, duración, ritmo, FC media/máx |
| `get_activity` | Detalle completo de una actividad (+ workouts asociados) |
| `get_activity_streams` | Series temporales del archivo FIT original (FC, ritmo, cadencia, altitud, potencia), submuestreadas |
| `get_sleep` | Sueño por noche |
| `get_hrv` | HRV nocturna |
| `get_daily_summary` | FC en reposo, pasos, estrés, Body Battery |
| `get_user_zones` | Zonas de FC configuradas |

## Arquitectura

```
Claude (web/móvil) ──HTTPS + Bearer──► Tailscale Funnel ──► 127.0.0.1:8765/mcp
                                                                   │
                                                    Servidor MCP (Python, streamable-http)
                                                                   │
                                       Token manager (24 h, se renueva solo) ──► Garmin Personal API
```

- El servidor solo escucha en `127.0.0.1`: el único acceso externo es el túnel.
- Cada request necesita `Authorization: Bearer <MCP_BEARER_TOKEN>` (comparación en tiempo constante). Sin él: `401`.
- Rate limiting por IP real (último valor de `X-Forwarded-For`, que agrega el túnel).
- El access token de Garmin dura 24 h y no hay refresh token: el servidor lo renueva desde la clave cuando le queda menos de 1 h, y reintenta una vez si Garmin responde `401`.

## Instalación

Requisitos: Python 3.12+, una cuenta de Garmin Connect, un equipo encendido 24/7 (probado en macOS).

```bash
git clone https://github.com/carlosandres555/garmin-mcp.git
cd garmin-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
```

### 1. Clave de Garmin

1. Entra a [Garmin Connect → Personal API Key](https://connect.garmin.com/app/settings/personalApiToken), crea una clave (recomendado: 1 año) y **cópiala** (solo se muestra una vez).
2. Guárdala en un archivo fuera del repo, **sin pegarla en ningún chat ni comando**:

   ```bash
   mkdir -p ~/.config/garmin
   pbpaste > ~/.config/garmin/connect-personal-api-key   # macOS; en Linux usa tu editor
   chmod 600 ~/.config/garmin/connect-personal-api-key
   ```

### 2. Configuración

```bash
cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # pégalo en MCP_BEARER_TOKEN
```

### 3. Probar que Garmin responde

```bash
.venv/bin/python scripts/probe.py
```

Imprime solo la estructura de los datos. Las respuestas completas quedan en `data/probe/`, que está en `.gitignore`.

### 4. Correr el servidor

```bash
.venv/bin/garmin-mcp
curl -s localhost:8765/health      # {"status":"ok"}
```

Probar desde Claude Code en local:

```bash
claude mcp add --transport http garmin http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer $(grep MCP_BEARER_TOKEN .env | cut -d= -f2)"
```

### 5. Exponerlo y conectarlo a Claude

Ver [docs/deploy.md](docs/deploy.md): Tailscale Funnel (gratis, sin dominio) o Cloudflare Tunnel, `launchd` y registro como conector personalizado en Claude (URL `https://<tu-hostname>/mcp` y header `Authorization: Bearer ...`).

## Seguridad

- Nunca subas `.env`, la clave, `data/` ni archivos `.fit`/`.zip`: el `.gitignore` ya los excluye. Revisa `git status` antes de cada commit.
- Los logs no incluyen tokens, claves ni contenido de respuestas.
- Si sospechas que el bearer token se filtró: genera uno nuevo, actualiza `.env` y el conector en Claude.
- Si sospechas que la clave de Garmin se filtró: bórrala en Garmin Connect (invalida también sus tokens) y crea otra.

## Desarrollo

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Endpoints usados: [docs/endpoints.md](docs/endpoints.md).

## Licencia

MIT
