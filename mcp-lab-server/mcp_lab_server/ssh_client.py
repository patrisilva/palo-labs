from __future__ import annotations

import re
import time
from typing import Iterable

import paramiko

from .credentials import Credentials, get_setting


class SSHCommandError(RuntimeError):
    pass


def _strip_ansi(text: str) -> str:
    ansi = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
    return ansi.sub("", text)


def _clean_output(text: str, command: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _strip_ansi(text)
    # Remove echoed command and trailing prompt lines where practical
    lines = text.split("\n")
    if lines and lines[0].strip() == command.strip():
        lines = lines[1:]
    # drop common trailing prompt-only line
    while lines and not lines[-1].strip():
        lines.pop()
    if lines:
        last = lines[-1].strip()
        if re.match(r"^[\w.\-@()/:]+[>#]\s*$", last):
            lines = lines[:-1]
    return "\n".join(lines).rstrip()


def _read_until_prompt(
    chan: paramiko.Channel,
    prompt_re: re.Pattern[str],
    timeout: float,
) -> str:
    deadline = time.time() + timeout
    buf = ""
    while time.time() < deadline:
        if chan.recv_ready():
            chunk = chan.recv(65535).decode("utf-8", errors="ignore")
            buf += chunk
            # Prompt detection on the last non-empty line
            cleaned = _strip_ansi(buf).replace("\r\n", "\n").replace("\r", "\n")
            lines = [l for l in cleaned.split("\n") if l.strip() != ""]
            if lines and prompt_re.search(lines[-1]):
                return buf
        else:
            time.sleep(0.1)
    raise TimeoutError(f"Timed out waiting for prompt. Partial output:\n{_strip_ansi(buf)[-1200:]}")


def _send(chan: paramiko.Channel, text: str) -> None:
    chan.send(text)
    # small pacing helps some network OSes
    time.sleep(0.05)


def ssh_run_commands(
    host: str,
    creds: Credentials,
    commands: Iterable[str],
    *,
    device_type: str,
    timeout: float | None = None,
    command_timeout: float | None = None,
) -> str:
    """Run commands over an interactive SSH shell.

    This is intentionally simple and dependency-light (Paramiko only) so it works
    in minimal lab environments for Cisco IOL, Arista EOS, and PAN-OS CLI.
    """
    timeout = float(timeout if timeout is not None else float(get_setting("SSH_TIMEOUT", "15") or 15))
    command_timeout = float(
        command_timeout if command_timeout is not None else float(get_setting("COMMAND_TIMEOUT", "30") or 30)
    )

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    try:
        client.connect(
            hostname=host,
            username=creds.username,
            password=creds.password,
            look_for_keys=False,
            allow_agent=False,
            timeout=timeout,
            auth_timeout=timeout,
            banner_timeout=timeout,
        )
        chan = client.invoke_shell()
        chan.settimeout(command_timeout)

        # Generic prompt: hostname>, hostname#, hostname(config)#, etc.
        prompt_re = re.compile(r"[>#]\s*$")

        # Drain initial banner/prompt
        try:
            _read_until_prompt(chan, prompt_re, timeout=command_timeout)
        except TimeoutError:
            # Some devices are slow to show prompt; continue and try sending a newline
            _send(chan, "\n")
            _read_until_prompt(chan, prompt_re, timeout=command_timeout)

        # Disable paging per platform
        disable_paging = []
        if device_type == "cisco_ios":
            disable_paging = ["terminal length 0", "terminal width 511"]
        elif device_type == "arista_eos":
            disable_paging = ["terminal length 0", "terminal width 511"]
        elif device_type == "paloalto_panos":
            disable_paging = ["set cli pager off", "set cli scripting-mode on"]

        outputs: list[str] = []
        for cmd in [*disable_paging, *list(commands)]:
            cmd = cmd.strip()
            if not cmd:
                continue
            _send(chan, cmd + "\n")
            raw = _read_until_prompt(chan, prompt_re, timeout=command_timeout)
            cleaned = _clean_output(raw, cmd)
            # Don't include paging setup noise in final result
            if cmd not in disable_paging:
                outputs.append(f"$ {cmd}\n{cleaned}".strip())

        return "\n\n".join(outputs).strip() + ("\n" if outputs else "")
    finally:
        try:
            client.close()
        except Exception:
            pass
