from __future__ import annotations

import asyncio
import os
from typing import Any

from mcp.server.mcpserver import MCPServer

from .credentials import get_credentials, load_env
from .drivers import run_device_commands
from .inventory import get_device, load_inventory


mcp = MCPServer("containerlab-lab")


def _err(message: str, **extra: Any) -> dict[str, Any]:
    payload = {"ok": False, "error": message}
    payload.update(extra)
    return payload


@mcp.tool()
def list_devices() -> dict[str, Any]:
    """List supported lab devices from the containerlab topology.

    Returns device name, kind, platform, and management IP for Cisco IOL, Arista cEOS,
    and Palo Alto PAN-OS nodes.
    """
    try:
        devices = load_inventory()
        return {
            "ok": True,
            "count": len(devices),
            "devices": [d.to_dict() for d in sorted(devices.values(), key=lambda x: x.name)],
        }
    except Exception as e:
        return _err(str(e))


@mcp.tool()
def get_device_info(name: str) -> dict[str, Any]:
    """Get inventory/connection info for a single lab device by name."""
    try:
        device = get_device(name)
        return {"ok": True, "device": device.to_dict()}
    except Exception as e:
        return _err(str(e))


@mcp.tool()
async def run_show_command(
    name: str,
    command: str,
    transport: str | None = None,
) -> dict[str, Any]:
    """Run a read-only/show command on a lab device.

    Args:
        name: Device name from the topology (e.g. isp1, leaf1, firewall).
        command: Command to run (e.g. "show ip interface brief", "show version").
        transport: Optional transport override. Arista: ssh|eapi|auto. Palo Alto: ssh|api. Cisco: ssh.

    Notes:
        - Cisco IOL uses SSH.
        - Arista cEOS can use SSH or eAPI (or auto).
        - Palo Alto can use SSH or API. For API, plain show commands are best-effort converted to XML;
          for complex PAN-OS operational commands prefer SSH or pass XML.
    """
    try:
        device = get_device(name)
        creds = get_credentials(device.name, device.platform)
        result = await asyncio.to_thread(run_device_commands, device, creds, command, transport=transport)
        return result.to_dict()
    except Exception as e:
        return _err(str(e), device=name, command=command)


@mcp.tool()
async def run_commands(
    name: str,
    commands: list[str],
    transport: str | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    """Run one or more commands on a lab device (can make changes).

    Args:
        name: Device name from the topology.
        commands: List of commands to execute in order.
        transport: Optional transport override (ssh/eapi/api/auto depending on platform).
        confirm: Safety gate. Must be true to execute, since commands may change device state.

    Use this for configuration changes (e.g. config mode commands). For read-only checks,
    prefer run_show_command.
    """
    if not confirm:
        return _err(
            "Refusing to run commands without confirm=true. These commands may modify device state.",
            device=name,
            commands=commands,
        )
    if not commands:
        return _err("No commands provided.", device=name)
    try:
        device = get_device(name)
        creds = get_credentials(device.name, device.platform)
        result = await asyncio.to_thread(run_device_commands, device, creds, commands, transport=transport)
        return result.to_dict()
    except Exception as e:
        return _err(str(e), device=name, commands=commands)


@mcp.tool()
async def configure_device(
    name: str,
    config_lines: list[str],
    transport: str | None = None,
    confirm: bool = False,
    save: bool = False,
) -> dict[str, Any]:
    """Apply configuration lines to a device using a platform-appropriate wrapper.

    Args:
        name: Device name.
        config_lines: Configuration commands (without entering config mode for Cisco/Arista).
        transport: Optional transport override.
        confirm: Must be true to apply changes.
        save: If true, also issue a save command when supported.

    Platform behavior:
        - Cisco IOL: enters `configure terminal`, applies lines, exits, optional `write memory`.
        - Arista EOS: enters `configure`, applies lines, exits, optional `write memory`.
        - Palo Alto PAN-OS (SSH): sends lines as-is (you should include `configure`, `set ...`, `commit` as needed).
          Save is not automatic beyond commit.
    """
    if not confirm:
        return _err(
            "Refusing to apply configuration without confirm=true.",
            device=name,
            config_lines=config_lines,
        )
    if not config_lines:
        return _err("No config_lines provided.", device=name)

    try:
        device = get_device(name)
        creds = get_credentials(device.name, device.platform)

        if device.platform == "cisco_ios":
            commands = ["configure terminal", *config_lines, "end"]
            if save:
                commands.append("write memory")
        elif device.platform == "arista_eos":
            commands = ["configure", *config_lines, "end"]
            if save:
                commands.append("write memory")
        elif device.platform == "paloalto_panos":
            # PAN-OS config workflow is different (set/edit/commit). Do not guess.
            commands = list(config_lines)
            if save:
                # No-op: PAN-OS persists via commit; keep explicit.
                pass
        else:
            return _err(f"Unsupported platform: {device.platform}", device=name)

        result = await asyncio.to_thread(run_device_commands, device, creds, commands, transport=transport)
        payload = result.to_dict()
        payload["applied_commands"] = commands
        return payload
    except Exception as e:
        return _err(str(e), device=name)


def main() -> None:
    # Load .env before reading transport settings so MCP_TRANSPORT/MCP_HOST/MCP_PORT
    # from the project .env take effect (explicit process env vars still win).
    load_env()

    transport = os.environ.get("MCP_TRANSPORT", "stdio").strip().lower()
    if transport == "stdio":
        mcp.run()
        return

    host = os.environ.get("MCP_HOST", "127.0.0.1")
    port = int(os.environ.get("MCP_PORT", "8000"))
    http_path = os.environ.get("MCP_HTTP_PATH", "/mcp")

    if transport in ("streamable-http", "streamable_http", "http"):
        # Streamable HTTP (recommended for remote HTTP access)
        mcp.run(transport="streamable-http", host=host, port=port, streamable_http_path=http_path)
    elif transport == "sse":
        mcp.run(transport="sse", host=host, port=port)
    else:
        raise SystemExit(
            f"Unknown MCP_TRANSPORT={transport!r}. Use 'stdio', 'streamable-http' (or 'http'), or 'sse'."
        )


if __name__ == "__main__":
    main()
