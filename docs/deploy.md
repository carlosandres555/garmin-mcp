# Deployment on macOS: tunnel, auto-start and Claude connector

Tested on an Apple Silicon Mac mini. The server only listens on `127.0.0.1`; Tailscale Funnel publishes it over HTTPS.

## 1. Keep the machine awake

```bash
sudo pmset -a sleep 0 disksleep 0 autorestart 1   # autorestart: power back on after an outage
```

> **FileVault:** if it is on, after a reboot the Mac waits for your password before any service starts.
> Use `sudo fdesetup authrestart` for planned reboots. After a power outage you will need to unlock it once by hand.

## 2. Tailscale Funnel: stable public URL, free, no domain needed

Works behind CGNAT and needs no open ports.

```bash
brew install tailscale
sudo brew services start tailscale     # system daemon, survives reboots
sudo tailscale up                      # open the link and sign in
sudo tailscale funnel --bg 8765        # the first time it asks you to enable HTTPS/Funnel: approve and rerun
tailscale funnel status                # shows your URL: https://<machine>.<tailnet>.ts.net
```

Put the hostname, without `https://`, in `.env`:

```
PUBLIC_HOSTNAME=<machine>.<tailnet>.ts.net
```

If it does not match, the server rejects requests that arrive through the tunnel with `421`.

> **Alternative:** Cloudflare Tunnel, if you own a domain on Cloudflare. Point the tunnel at `http://127.0.0.1:8765`; everything else is the same.

## 3. Auto-start (launchd)

```bash
sudo ./deploy/install-launchd.sh
```

This installs a LaunchDaemon that:
- starts at boot, without anyone logging in;
- runs as your user, not root;
- restarts the process automatically if it dies.

Logs: `~/Library/Logs/garmin-mcp.log`. Uninstall: `sudo ./deploy/install-launchd.sh --uninstall`.

After changing the code or `.env`, restart the service:

```bash
sudo launchctl kickstart -k system/com.garmin-mcp.server
```

## 4. Verify from outside

```bash
curl -s https://<your-hostname>/health                                      # {"status":"ok"}
curl -s -o /dev/null -w "%{http_code}\n" -X POST https://<your-hostname>/mcp  # 401
```

## 5. Connect it to Claude

In claude.ai, open **Settings → Connectors → Add custom connector**:

- **Server URL:** `https://<your-hostname>/mcp`
- **Sign-in method:** API key, detected automatically. Paste your `MCP_BEARER_TOKEN`, **without** the `Bearer ` prefix, and leave **Send as** set to `Authorization: Bearer`.

To copy the token without printing it:

```bash
grep ^MCP_BEARER_TOKEN .env | cut -d= -f2 | tr -d '\n' | pbcopy
```

Then enable the connector in a chat and ask: *"How did my last run go?"*. The connector belongs to your account, so it also works in the mobile app.

## What to expect in the logs

A few minutes after enabling Funnel you will see rejected (`401`) requests to paths like `/graphql` or `/api`. These are bots that scan every new HTTPS certificate. This is normal: without the bearer token they cannot read anything.

You will also see one `401` to `/.well-known/oauth-authorization-server` when you add the connector. That is Claude checking for OAuth before falling back to the API key.
