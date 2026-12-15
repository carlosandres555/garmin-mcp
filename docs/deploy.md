# Despliegue en macOS: túnel, arranque automático y conector en Claude

Probado en un Mac mini con Apple Silicon. El servidor solo escucha en `127.0.0.1`; Tailscale Funnel lo publica por HTTPS.

## 1. Que el equipo no se suspenda

```bash
sudo pmset -a sleep 0 disksleep 0 autorestart 1   # autorestart: se enciende solo tras un corte de luz
```

> **FileVault:** si está activado, después de reiniciar el Mac espera la contraseña antes de arrancar cualquier servicio.
> Para reinicios planeados usa `sudo fdesetup authrestart`. Tras un corte de luz tendrás que desbloquearlo a mano una vez.

## 2. Tailscale Funnel: URL pública fija, gratis y sin dominio

Funciona detrás de CGNAT y sin abrir puertos.

```bash
brew install tailscale
sudo brew services start tailscale     # daemon del sistema, sobrevive a reinicios
sudo tailscale up                      # abre el link e inicia sesión
sudo tailscale funnel --bg 8765        # la 1.ª vez pide activar HTTPS/Funnel en tu cuenta: aprueba y repite
tailscale funnel status                # muestra tu URL: https://<equipo>.<tailnet>.ts.net
```

Pon el hostname sin `https://` en `.env`:

```
PUBLIC_HOSTNAME=<equipo>.<tailnet>.ts.net
```

Si no coincide, el servidor rechaza las peticiones que llegan por el túnel con `421`.

> **Alternativa:** Cloudflare Tunnel si tienes un dominio propio en Cloudflare. Apunta el túnel a `http://127.0.0.1:8765`; el resto es igual.

## 3. Arranque automático (launchd)

```bash
sudo ./deploy/install-launchd.sh
```

Instala un LaunchDaemon que:
- arranca al encender el equipo, sin iniciar sesión;
- corre con tu usuario, no como root;
- se reinicia solo si el proceso muere.

Logs: `~/Library/Logs/garmin-mcp.log`. Desinstalar: `sudo ./deploy/install-launchd.sh --uninstall`.

Si cambias el código o el `.env`, reinicia el servicio:

```bash
sudo launchctl kickstart -k system/com.garmin-mcp.server
```

## 4. Verificar desde fuera

```bash
curl -s https://<tu-hostname>/health                                   # {"status":"ok"}
curl -s -o /dev/null -w "%{http_code}\n" -X POST https://<tu-hostname>/mcp   # 401
```

## 5. Conectarlo en Claude

En claude.ai: **Configuración → Conectores → Añadir conector personalizado**.

- **URL:** `https://<tu-hostname>/mcp`
- **Request headers:** `Authorization` = `Bearer <MCP_BEARER_TOKEN de tu .env>`

Luego actívalo en un chat y pregunta: *"¿Cómo salió mi último trote?"*. El conector queda en tu cuenta, así que también funciona desde la app móvil.

## Qué esperar en los logs

Minutos después de activar Funnel verás requests rechazados (`401`) a rutas como `/graphql` o `/api`. Son bots que escanean todo certificado HTTPS nuevo, y es normal: sin el bearer token no pueden leer nada.
