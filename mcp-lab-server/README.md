# MCP Lab Server (Containerlab / Palo Alto dual-ISP lab)

Small MCP server that exposes tools to inspect and operate the network devices in this Containerlab lab:

- **Cisco IOL** (`isp1`, `isp2`) via **SSH**
- **Arista cEOS** (leaf/spine/superspine) via **SSH** and/or **eAPI**
- **Palo Alto PAN-OS** (`firewall`) via **SSH** or **PAN-OS XML API**

The server reads device inventory from the lab topology file
(`../palo-dual-isp-simple.clab.yml` by default) and credentials from a local
`.env`.

## Layout

```text
mcp-lab-server/
  .env.example
  pyproject.toml
  README.md
  mcp_lab_server/
    server.py        # MCP tool definitions
    inventory.py     # loads devices from containerlab topology
    credentials.py   # loads .env credentials
    drivers.py       # platform-specific command execution
    ssh_client.py    # minimal interactive SSH runner (Paramiko)
```

## Setup

```bash
cd mcp-lab-server
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
cp .env.example .env
# edit .env with real credentials if needed
```

## Credentials (.env)

Per-platform defaults:

- `ARISTA_USERNAME` / `ARISTA_PASSWORD`
- `CISCO_USERNAME` / `CISCO_PASSWORD`
- `PALOALTO_USERNAME` / `PALOALTO_PASSWORD`

The values in `.env.example` are placeholders. Replace them with credentials
for your lab devices; do not commit `.env` or real credentials.

Optional per-device overrides (normalized to uppercase): `ISP1_USERNAME`, `FIREWALL_PASSWORD`, etc.

Palo Alto API options:

- `PALOALTO_API_KEY` (or `FIREWALL_API_KEY`) to use an existing API key
- otherwise the server requests a key using username/password

Transport overrides:

- Arista: `ARISTA_TRANSPORT=ssh|eapi|auto` (default `ssh`)
- Palo Alto: `PALOALTO_TRANSPORT=ssh|api` (default `ssh`)

## Run the MCP server

### Option A: stdio (default, local clients)

```bash
cd mcp-lab-server
source .venv/bin/activate
mcp-lab-server
```

Or:

```bash
python -m mcp_lab_server.server
```

### Option B: Streamable HTTP (remote access, e.g. from another machine)

Set env vars in `.env` (or export them), for example:

```bash
MCP_TRANSPORT=streamable-http
MCP_HOST=127.0.0.1
MCP_PORT=8000
MCP_HTTP_PATH=/mcp
```

The HTTP server binds to loopback by default and has no built-in HTTP
authentication. Only bind it to a non-loopback address when protected by
trusted network controls and an authenticated access layer.

Then start the server (values in `.env` are used; explicit environment variables override them):

```bash
cd mcp-lab-server
source .venv/bin/activate
mcp-lab-server
```

From another machine on a trusted network, the MCP endpoint is:

- `http://<server-address>:8000/mcp` (Streamable HTTP)

Notes:
- `MCP_TRANSPORT=sse` is also supported (legacy SSE), but Streamable HTTP is recommended.
- Ensure the host firewall allows TCP `8000` (or your chosen port).
- HTTP and SSE do not add authentication in this server. Do not expose the
  endpoint to untrusted networks; use an authenticated access layer for remote
  access.

## MCP tools

- `list_devices()` — list supported lab devices from the topology
- `get_device_info(name)` — show device details (kind/platform/mgmt IP)
- `run_show_command(name, command, transport=None)` — run a read-only command
- `run_commands(name, commands, transport=None, confirm=False)` — run commands (requires `confirm=true`)
- `configure_device(name, config_lines, transport=None, confirm=False, save=False)` — apply config with platform wrapper

`run_show_command` does not validate that a command is read-only. Use it only
for operational commands; use the confirmation-gated tools for changes.

## Notes / safety

- `run_commands` and `configure_device` require `confirm=true` to avoid accidental changes.
- The confirmation flag is an execution guard, not authentication or
  authorization. SSH host keys are automatically accepted; HTTPS certificate
  verification is disabled by default (`VERIFY_SSL=false`).
- **Cisco/Arista** configuration is wrapped with config mode (`configure terminal` / `configure`) and optional save.
- **Palo Alto** config workflow is different (`configure`, `set ...`, `commit`). The server does **not** guess commit behavior; pass the exact PAN-OS CLI lines you want when using SSH, or use API/XML intentionally.
- For PAN-OS API `run_show_command`, plain `show ...` commands are best-effort converted to XML op requests. For complex/precise ops, pass XML (e.g. `<show><system><info/></system></show>`) or use SSH transport.
- Default topology source is `../palo-dual-isp-simple.clab.yml`. Override with `CLAB_TOPOLOGY_FILE=/path/to/topology.clab.yml`.

## Example MCP client config

### stdio (local)

```json
{
  "mcpServers": {
    "containerlab-lab": {
      "command": "/absolute/path/to/palo-labs/mcp-lab-server/.venv/bin/mcp-lab-server",
      "args": [],
      "env": {
        "MCP_LAB_ENV_FILE": "/absolute/path/to/palo-labs/mcp-lab-server/.env",
        "MCP_TRANSPORT": "stdio"
      }
    }
  }
}
```

### Streamable HTTP (remote)

If your client supports Streamable HTTP MCP transport, point it to an endpoint
on a trusted network:

- `http://<server-address>:8000/mcp`

(Exact config keys vary by client; some call it “URL”, “HTTP MCP server”, or `url`/`transport: http`.)
