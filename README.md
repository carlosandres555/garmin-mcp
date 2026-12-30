# garmin-mcp

[![tests](https://github.com/carlosandres555/garmin-mcp/actions/workflows/tests.yml/badge.svg)](https://github.com/carlosandres555/garmin-mcp/actions/workflows/tests.yml)
[![garmin-mcp MCP server](https://glama.ai/mcp/servers/carlosandres555/garmin-mcp/badges/score.svg)](https://glama.ai/mcp/servers/carlosandres555/garmin-mcp)

A **self-hosted** MCP server that gives Claude (web, desktop and mobile) **read-only** access to **your own** Garmin Connect data through the official [Garmin Connect Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api).

> Stop sending screenshots of your workouts to Claude. Ask *"How did yesterday's run go?"* and let it read the real data: laps, intervals, time in HR zones, running dynamics, sleep and HRV.

<p align="center">
  <img src="docs/images/example-analysis.png" alt="Claude analyzing a run/walk interval session using garmin-mcp: interval structure, every run block, running dynamics, training load and a misconfigured HR zone target" width="600">
</p>
<p align="center"><em>Claude on the web, analyzing a run/walk session with <code>list_activities</code> + <code>get_activity</code>. It even caught a misconfigured HR target.</em></p>

## ⚠️ Before you start

- **Personal use only.** The Personal API is meant for individuals accessing *their own* data. Everyone using this repo must create **their own key** and run **their own server**. Do not expose your data to third parties or run this as a service for other people; that requires Garmin's approval.
- **Read the terms** Garmin shows when you create your key.
- **Read-only.** A personal key cannot push workouts or courses to your watch; those APIs are business-tier only.
- This project is not affiliated with Garmin or Anthropic.

## Tools

| Tool | Returns |
|---|---|
| `list_activities` | Activities in a date range: id, type, distance, duration, pace, avg/max HR, time in HR zones |
| `get_activity` | Full session analysis: summary (pace, HR, cadence, power, running dynamics, training effect), interval summary, every lap with its workout step, time in each HR zone, planned workout |
| `get_activity_streams` | Time series from the original FIT file (HR, pace, cadence, altitude, power), downsampled |
| `get_sleep` | Sleep per night |
| `get_hrv` | Overnight HRV |
| `get_daily_summary` | Resting HR, steps, stress, Body Battery, respiration |
| `get_user_zones` | Configured HR zones and calculation method |

GPS coordinates, your name and profile picture are stripped before anything is sent to Claude.

## Architecture

```
Claude (web/mobile) ──HTTPS + Bearer──► Tailscale Funnel ──► 127.0.0.1:8765/mcp
                                                                    │
                                                     MCP server (Python, streamable-http)
                                                                    │
                                     Token manager (24 h, auto-renewed) ──► Garmin Personal API
```

- The server only listens on `127.0.0.1`; the tunnel is the only way in.
- Every request needs `Authorization: Bearer <MCP_BEARER_TOKEN>`, compared in constant time. Without it the server returns `401`.
- Requests whose `Host` header is not your tunnel hostname are rejected with `421` (DNS-rebinding protection).
- Per-IP rate limiting uses the last `X-Forwarded-For` value, which the tunnel appends and clients cannot forge.
- Garmin access tokens last 24 h and there are no refresh tokens. The server re-exchanges your key when less than 1 h is left, and retries once if Garmin returns `401`.

## Setup

Requirements: Python 3.12+, a Garmin Connect account, a machine that stays on (tested on a Mac mini).

```bash
git clone https://github.com/carlosandres555/garmin-mcp.git
cd garmin-mcp
python3 -m venv .venv
.venv/bin/pip install -e .
```

### 1. Garmin API key

1. Go to [Garmin Connect → Personal API Key](https://connect.garmin.com/app/settings/personalApiToken), create a key (1 year recommended) and **copy it**. It is shown only once.
2. Save it to a file outside the repo, **without pasting it into any chat or command line**:

   ```bash
   mkdir -p ~/.config/garmin
   # copy the key to your clipboard first, then:
   pbpaste > ~/.config/garmin/connect-personal-api-key    # macOS; on Linux use your editor
   chmod 600 ~/.config/garmin/connect-personal-api-key
   ```

### 2. Configuration

```bash
cp .env.example .env && chmod 600 .env
python3 -c "import secrets; print(secrets.token_urlsafe(32))"   # paste into MCP_BEARER_TOKEN
```

### 3. Check that Garmin responds

```bash
.venv/bin/python scripts/probe.py
```

The script prints only the structure of the data. Full responses are saved to `data/probe/`, which is git-ignored.

### 4. Run the server

```bash
.venv/bin/garmin-mcp
curl -s localhost:8765/health      # {"status":"ok"}
```

To try it locally from Claude Code:

```bash
claude mcp add --transport http garmin http://127.0.0.1:8765/mcp \
  --header "Authorization: Bearer $(grep MCP_BEARER_TOKEN .env | cut -d= -f2)"
```

### 5. Expose it and connect Claude

See [docs/deploy.md](docs/deploy.md). It covers:

- Tailscale Funnel: free, no domain needed. Cloudflare Tunnel works too.
- Auto-start with `launchd`.
- Adding a custom connector in Claude with URL `https://<your-hostname>/mcp` and your bearer token as the API key.

### 6. Optional: web dashboard

A responsive dashboard (UI in Spanish) with today's recovery signals, easy-pace progress, weekly and monthly volume, HR zones, run details with laps, and a race plan. It is off by default. To enable it, set in `.env`:

```bash
DASHBOARD_PASSWORD=...          # 12+ characters, different from MCP_BEARER_TOKEN
DASHBOARD_RACE_DATE=YYYY-MM-DD  # optional
DASHBOARD_RACE_KM=21            # optional: 10, 21 or 42
```

Restart the server and open `https://<your-hostname>/dashboard/`. Data is refreshed from Garmin when you open the page and it is older than 15 minutes; the last good copy is kept in `~/.config/garmin-mcp/dashboard.json`.

## Security

- The dashboard is on the same public hostname as the MCP server. It has its own password, a signed `HttpOnly` session cookie (30 days) and a limit on wrong passwords. Changing the password signs every device out.

- Never commit `.env`, your key, `data/`, or `.fit`/`.zip` files. `.gitignore` already excludes them; still check `git status` before committing.
- Logs never contain tokens, keys or response bodies.
- If you think the bearer token leaked, generate a new one, update `.env`, restart the service and update the connector in Claude.
- If you think your Garmin key leaked, delete it in Garmin Connect (this also invalidates its tokens) and create a new one.

## Glama

garmin-mcp is listed on [Glama](https://glama.ai/mcp/servers/carlosandres555/garmin-mcp), where you can browse its tools and check its quality score before installing.

## Development

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/pytest
```

Endpoints used and what real responses contain: [docs/endpoints.md](docs/endpoints.md).

## License

MIT
