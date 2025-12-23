# YL-DIP MCP

Standalone MCP server for remote translation. Includes a web control panel and supports any provider, model, URL, and API key.

## Features
- MCP over SSE (`/mcp/sse`) and Streamable HTTP (`/mcp`)
- Web control panel (`/admin`, `/admin/mcp`)
- Provider config: base_url or endpoint_url, model, api_key or api_key_env, headers, timeout

## Quickstart (local)

Install:
```
pip install -r requirements.txt
```

Run (PowerShell):
```
$env:YLDIP_ADMIN_PASSWORD = "change-me"
$env:YLDIP_SECRET_KEY = "change-me"
python -m yldip
```

Run (bash):
```
export YLDIP_ADMIN_PASSWORD=change-me
export YLDIP_SECRET_KEY=change-me
python -m yldip
```

Admin panel:
- http://127.0.0.1:8000/admin
- http://127.0.0.1:8000/admin/mcp

MCP endpoints:
- SSE: http://127.0.0.1:8000/mcp/sse
- Streamable HTTP: http://127.0.0.1:8000/mcp

## Render deployment (Docker)

1) Create a new Render Web Service (Docker).
2) Add a persistent disk mounted at `/data`.
3) Set environment variables:
   - `YLDIP_ADMIN_PASSWORD` (required)
   - `YLDIP_SECRET_KEY` (required)
   - `YLDIP_HOME=/data` (recommended)
4) Deploy.
5) Open `https://<your-domain>/admin/mcp` to configure providers.

## Example MCP config (SSE)
```
{
  "mcpServers": {
    "yl-dip": {
      "transport": {
        "type": "sse",
        "url": "https://<your-domain>/mcp/sse"
      }
    }
  }
}
```

## Health check
- https://<your-domain>/health
