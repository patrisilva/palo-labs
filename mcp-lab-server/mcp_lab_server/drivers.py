from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import json

import requests
import urllib3

from .credentials import Credentials, get_bool_setting, get_setting
from .inventory import Device
from .ssh_client import ssh_run_commands


@dataclass
class CommandResult:
    device: str
    platform: str
    transport: str
    host: str
    command: str | None
    ok: bool
    output: str
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "device": self.device,
            "platform": self.platform,
            "transport": self.transport,
            "host": self.host,
            "command": self.command,
            "ok": self.ok,
            "output": self.output,
            "error": self.error,
        }


def _normalize_commands(commands: list[str] | str) -> list[str]:
    if isinstance(commands, str):
        # allow multi-line input
        parts = [c.strip() for c in commands.splitlines() if c.strip()]
        return parts if parts else [commands.strip()]
    return [c.strip() for c in commands if c and c.strip()]


def run_cisco_commands(device: Device, creds: Credentials, commands: list[str] | str) -> CommandResult:
    cmd_list = _normalize_commands(commands)
    try:
        output = ssh_run_commands(device.host, creds, cmd_list, device_type="cisco_ios")
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport="ssh",
            host=device.host,
            command="; ".join(cmd_list),
            ok=True,
            output=output,
        )
    except Exception as e:
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport="ssh",
            host=device.host,
            command="; ".join(cmd_list),
            ok=False,
            output="",
            error=str(e),
        )


def _arista_eapi_request(host: str, creds: Credentials, commands: list[str]) -> str:
    verify_ssl = get_bool_setting("VERIFY_SSL", False)
    if not verify_ssl:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    timeout = float(get_setting("COMMAND_TIMEOUT", "30") or 30)
    url = f"https://{host}/command-api"
    payload = {
        "jsonrpc": "2.0",
        "method": "runCmds",
        "params": {
            "version": 1,
            "cmds": commands,
            "format": "text",
        },
        "id": "mcp-lab-server",
    }

    resp = requests.post(
        url,
        json=payload,
        auth=(creds.username, creds.password),
        verify=verify_ssl,
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"eAPI error: {data['error']}")
    result = data.get("result", [])
    # result is a list aligned with cmds; each item may contain 'output'
    chunks: list[str] = []
    for cmd, item in zip(commands, result):
        if isinstance(item, dict):
            out = item.get("output")
            if out is None:
                # Some commands return structured data when format!=text; stringify fallback
                out = json.dumps(item, indent=2)
        else:
            out = str(item)
        chunks.append(f"$ {cmd}\n{out}".rstrip())
    return "\n\n".join(chunks).rstrip() + "\n"


def run_arista_commands(
    device: Device,
    creds: Credentials,
    commands: list[str] | str,
    *,
    transport: str | None = None,
) -> CommandResult:
    cmd_list = _normalize_commands(commands)
    chosen = (transport or creds.transport or get_setting("ARISTA_TRANSPORT", "ssh") or "ssh").lower()
    if chosen not in {"ssh", "eapi", "auto"}:
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport=chosen,
            host=device.host,
            command="; ".join(cmd_list),
            ok=False,
            output="",
            error="Invalid Arista transport. Use 'ssh', 'eapi', or 'auto'.",
        )

    # auto: prefer eAPI for show commands, fall back to ssh
    if chosen == "auto":
        if all(c.lower().startswith(("show", "ping", "traceroute")) for c in cmd_list):
            chosen = "eapi"
        else:
            chosen = "ssh"

    try:
        if chosen == "eapi":
            output = _arista_eapi_request(device.host, creds, cmd_list)
            return CommandResult(
                device=device.name,
                platform=device.platform,
                transport="eapi",
                host=device.host,
                command="; ".join(cmd_list),
                ok=True,
                output=output,
            )
        # ssh
        output = ssh_run_commands(device.host, creds, cmd_list, device_type="arista_eos")
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport="ssh",
            host=device.host,
            command="; ".join(cmd_list),
            ok=True,
            output=output,
        )
    except Exception as e:
        # auto fallback from eapi to ssh
        if transport in (None, "auto") and (creds.transport in (None, "auto")) and chosen == "eapi":
            try:
                output = ssh_run_commands(device.host, creds, cmd_list, device_type="arista_eos")
                return CommandResult(
                    device=device.name,
                    platform=device.platform,
                    transport="ssh",
                    host=device.host,
                    command="; ".join(cmd_list),
                    ok=True,
                    output=output + "\n\n[Note: eAPI failed, fell back to SSH]\n",
                )
            except Exception as e2:
                return CommandResult(
                    device=device.name,
                    platform=device.platform,
                    transport="eapi+ssh",
                    host=device.host,
                    command="; ".join(cmd_list),
                    ok=False,
                    output="",
                    error=f"eAPI error: {e}; SSH fallback error: {e2}",
                )
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport=chosen,
            host=device.host,
            command="; ".join(cmd_list),
            ok=False,
            output="",
            error=str(e),
        )


def _palo_api_request(host: str, creds: Credentials, cmd: str, *, cmd_type: str = "op") -> str:
    verify_ssl = get_bool_setting("VERIFY_SSL", False)
    if not verify_ssl:
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    timeout = float(get_setting("COMMAND_TIMEOUT", "30") or 30)
    base = f"https://{host}/api/"

    # get API key if not provided
    api_key = creds.api_key
    if not api_key:
        key_resp = requests.get(
            base,
            params={"type": "keygen", "user": creds.username, "password": creds.password},
            verify=verify_ssl,
            timeout=timeout,
        )
        key_resp.raise_for_status()
        # parse lightweight without extra XML deps
        text = key_resp.text
        # <key>...</key>
        import re

        m = re.search(r"<key>([^<]+)</key>", text)
        if not m:
            raise RuntimeError(f"Failed to obtain PAN-OS API key: {text[:500]}")
        api_key = m.group(1)

    params: dict[str, Any] = {"type": cmd_type, "key": api_key}
    # For op commands, PAN-OS expects cmd=<show><system><info></info></system></show> or plain text depending.
    # We'll support both: if user passes XML-ish, send as-is; if plain 'show ...', wrap as <show>... not trivial.
    # Practical approach: use 'type=op' with cmd=<...> when XML, else use 'type=op' and cmd="command".
    if cmd.strip().startswith("<"):
        params["cmd"] = cmd
    else:
        # For simple CLI-like op commands, PAN-OS accepts <show><...> XML; but also supports "show system info"
        # via the CLI endpoint style is not available here. Use a best-effort wrapper for common "show ..." forms.
        # Fallback: send as <op command="..."> style is not supported; so we try a simple mapping.
        params["cmd"] = _palo_plain_to_xml(cmd)

    resp = requests.get(base, params=params, verify=verify_ssl, timeout=timeout)
    resp.raise_for_status()
    return resp.text


def _palo_plain_to_xml(command: str) -> str:
    """Best-effort conversion of common PAN-OS show commands to XML op format.

    Examples:
      show system info -> <show><system><info/></system></show>
      show interface all -> <show><interface>all</interface></show>
    If unknown, return the command wrapped as an op command element which PAN-OS may reject;
    caller should prefer explicit XML or SSH for complex cases.
    """
    parts = command.strip().split()
    if not parts:
        return "<show/>"
    # Build nested XML nodes; last token becomes a leaf if it looks like a value
    # Heuristic: tokens that are common values (all, logical, etc.) become text of parent
    value_tokens = {"all", "logical", "physical"}
    if len(parts) >= 2 and parts[-1] in value_tokens:
        nodes = parts[:-1]
        value = parts[-1]
        xml = f"<{nodes[-1]}>{value}</{nodes[-1]}>"
        for n in reversed(nodes[:-1]):
            xml = f"<{n}>{xml}</{n}>"
        return xml

    # default: nest all as empty elements, last as empty
    xml = f"<{parts[-1]}/>"
    for n in reversed(parts[:-1]):
        xml = f"<{n}>{xml}</{n}>"
    return xml


def run_paloalto_commands(
    device: Device,
    creds: Credentials,
    commands: list[str] | str,
    *,
    transport: str | None = None,
) -> CommandResult:
    cmd_list = _normalize_commands(commands)
    chosen = (transport or creds.transport or get_setting("PALOALTO_TRANSPORT", "ssh") or "ssh").lower()
    if chosen not in {"ssh", "api"}:
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport=chosen,
            host=device.host,
            command="; ".join(cmd_list),
            ok=False,
            output="",
            error="Invalid Palo Alto transport. Use 'ssh' or 'api'.",
        )

    try:
        if chosen == "api":
            outputs = []
            for cmd in cmd_list:
                outputs.append(f"$ {cmd}\n{_palo_api_request(device.host, creds, cmd)}".rstrip())
            return CommandResult(
                device=device.name,
                platform=device.platform,
                transport="api",
                host=device.host,
                command="; ".join(cmd_list),
                ok=True,
                output="\n\n".join(outputs) + "\n",
            )

        output = ssh_run_commands(device.host, creds, cmd_list, device_type="paloalto_panos")
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport="ssh",
            host=device.host,
            command="; ".join(cmd_list),
            ok=True,
            output=output,
        )
    except Exception as e:
        return CommandResult(
            device=device.name,
            platform=device.platform,
            transport=chosen,
            host=device.host,
            command="; ".join(cmd_list),
            ok=False,
            output="",
            error=str(e),
        )


def run_device_commands(
    device: Device,
    creds: Credentials,
    commands: list[str] | str,
    *,
    transport: str | None = None,
) -> CommandResult:
    if device.platform == "cisco_ios":
        return run_cisco_commands(device, creds, commands)
    if device.platform == "arista_eos":
        return run_arista_commands(device, creds, commands, transport=transport)
    if device.platform == "paloalto_panos":
        return run_paloalto_commands(device, creds, commands, transport=transport)
    return CommandResult(
        device=device.name,
        platform=device.platform,
        transport=transport or "unknown",
        host=device.host,
        command=str(commands),
        ok=False,
        output="",
        error=f"Unsupported platform: {device.platform}",
    )
