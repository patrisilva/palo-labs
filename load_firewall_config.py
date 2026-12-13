#!/usr/bin/env python3
"""Import a PAN-OS XML configuration and commit it through the XML API."""

from __future__ import annotations

import argparse
from pathlib import Path
import secrets
import ssl
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET


ENV_FILE = Path(__file__).resolve().parent / "palo-dual-isp-simple-configs" / ".env"
REQUIRED_ENV = ("firewall", "palo_username", "palo_password", "config_file")


class ScriptError(Exception):
    pass


def load_settings(path: Path) -> dict[str, str]:
    settings: dict[str, str] = {}
    for line_number, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            raise ScriptError(f"Invalid .env entry on line {line_number}.")

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value[:1] in {"'", '"'}:
            if len(value) < 2 or value[-1] != value[0]:
                raise ScriptError(f"Unclosed quoted value in .env on line {line_number}.")
            value = value[1:-1]
        else:
            value = value.split(" #", 1)[0].rstrip()
        settings[key] = value

    missing = [key for key in REQUIRED_ENV if not settings.get(key)]
    if missing:
        raise ScriptError(f"Missing required .env value(s): {', '.join(missing)}.")
    return settings


def resolve_config_path(value: str) -> Path:
    config_path = Path(value).expanduser()
    if config_path.is_absolute():
        candidates = [config_path]
    else:
        candidates = [Path.cwd() / config_path, ENV_FILE.parent / config_path]

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    raise ScriptError("The config_file path in .env does not point to a readable file.")


def api_post(
    host: str,
    fields: dict[str, str],
    *,
    context: ssl.SSLContext,
    upload: tuple[str, bytes] | None = None,
) -> ET.Element:
    url = f"https://{host}/api/"
    headers: dict[str, str] = {}

    if upload is None:
        body = urlencode(fields).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    else:
        boundary = f"----panos-{secrets.token_hex(16)}"
        parts: list[bytes] = []
        for name, value in fields.items():
            parts.extend(
                [
                    f"--{boundary}\r\n".encode(),
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode(),
                    value.encode("utf-8"),
                    b"\r\n",
                ]
            )
        filename, file_data = upload
        filename = filename.replace('"', "_").replace("\r", "_").replace("\n", "_")
        parts.extend(
            [
                f"--{boundary}\r\n".encode(),
                (
                    f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode("utf-8"),
                file_data,
                b"\r\n",
                f"--{boundary}--\r\n".encode(),
            ]
        )
        body = b"".join(parts)
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"

    request = Request(url, data=body, headers=headers, method="POST")
    try:
        with urlopen(request, context=context, timeout=30) as response:
            response_body = response.read()
    except HTTPError as error:
        raise ScriptError(f"PAN-OS API returned HTTP {error.code}.") from None
    except ssl.SSLError:
        raise ScriptError("TLS verification failed; use --insecure only for a trusted lab.") from None
    except URLError as error:
        reason = error.reason
        if isinstance(reason, ssl.SSLError):
            raise ScriptError("TLS verification failed; use --insecure only for a trusted lab.") from None
        raise ScriptError(f"Could not reach the firewall ({type(reason).__name__}).") from None
    except TimeoutError:
        raise ScriptError("The PAN-OS API request timed out.") from None

    try:
        return ET.fromstring(response_body)
    except ET.ParseError:
        raise ScriptError("The firewall returned an invalid XML response.") from None


def require_success(response: ET.Element, operation: str) -> None:
    status = response.get("status")
    if status != "success":
        raise ScriptError(f"{operation} failed (PAN-OS status: {status or 'unknown'}).")


def poll_commit(
    host: str,
    api_key: str,
    job_id: str,
    *,
    context: ssl.SSLContext,
    timeout: float,
) -> None:
    deadline = time.monotonic() + timeout
    command = ET.Element("show")
    jobs = ET.SubElement(command, "jobs")
    ET.SubElement(jobs, "id").text = job_id
    xml_command = ET.tostring(command, encoding="unicode")

    while True:
        response = api_post(
            host,
            {"type": "op", "key": api_key, "cmd": xml_command},
            context=context,
        )
        require_success(response, "Checking commit status")
        job = response.find(".//job")
        if job is None:
            raise ScriptError("PAN-OS returned no commit job status.")

        status = (job.findtext("status") or "").upper()
        if status == "FIN":
            result = (job.findtext("result") or "").upper()
            if result != "OK":
                raise ScriptError(f"PAN-OS commit job {job_id} failed.")
            return
        if status not in {"PEND", "ACT"}:
            raise ScriptError(f"PAN-OS returned unexpected commit job status: {status or 'unknown'}.")
        if time.monotonic() >= deadline:
            raise ScriptError(f"Timed out waiting for PAN-OS commit job {job_id}.")
        time.sleep(min(5, max(0, deadline - time.monotonic())))


def run(settings: dict[str, str], *, insecure: bool, yes: bool, timeout: float) -> None:
    host = settings["firewall"].strip()
    if not host or any(char in host for char in "/?#@"):
        raise ScriptError("The firewall value must be a hostname or IP address, without a URL scheme.")
    config_path = resolve_config_path(settings["config_file"].strip())
    try:
        config_data = config_path.read_bytes()
        config_root = ET.fromstring(config_data)
    except (ET.ParseError, OSError):
        raise ScriptError("config_file is not a readable, valid XML file.") from None
    if config_root.tag != "config":
        raise ScriptError("config_file must be a PAN-OS exported configuration with a <config> root.")

    print(f"Firewall: {host}")
    print(f"Configuration: {config_path.name}")
    print("This will load the configuration and commit it on the firewall.")
    if not insecure:
        print("TLS certificate verification is enabled.")

    api_key: str
    if insecure:
        print("WARNING: TLS verification is disabled.")
        context = ssl._create_unverified_context()
    else:
        context = ssl.create_default_context()

    if not yes:
        if not sys.stdin.isatty():
            raise ScriptError("Run interactively to confirm, or pass --yes to proceed.")
        try:
            confirmation = input("Type COMMIT to continue: ")
        except EOFError:
            raise ScriptError("Confirmation was not received.") from None
        if confirmation != "COMMIT":
            raise ScriptError("Cancelled.")

    key_response = api_post(
        host,
        {
            "type": "keygen",
            "user": settings["palo_username"],
            "password": settings["palo_password"],
        },
        context=context,
    )
    require_success(key_response, "API key generation")
    api_key = key_response.findtext(".//key") or ""
    if not api_key:
        raise ScriptError("PAN-OS did not return an API key.")

    import_response = api_post(
        host,
        {"type": "import", "category": "configuration", "key": api_key},
        context=context,
        upload=(config_path.name, config_data),
    )
    require_success(import_response, "Configuration import")
    print("Configuration imported.")

    load_element = ET.Element("load")
    config_element = ET.SubElement(load_element, "config")
    ET.SubElement(config_element, "from").text = config_path.name
    load_response = api_post(
        host,
        {"type": "op", "key": api_key, "cmd": ET.tostring(load_element, encoding="unicode")},
        context=context,
    )
    require_success(load_response, "Loading configuration")
    print("Configuration loaded; starting commit.")

    commit_response = api_post(
        host,
        {"type": "commit", "key": api_key, "cmd": "<commit></commit>"},
        context=context,
    )
    require_success(commit_response, "Starting commit")
    job_id = commit_response.findtext(".//job")
    if not job_id:
        raise ScriptError("PAN-OS did not return a commit job ID.")
    poll_commit(host, api_key, job_id, context=context, timeout=timeout)
    print(f"Configuration committed successfully (job {job_id}).")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--insecure",
        action="store_true",
        help="disable TLS certificate verification (use only with a trusted lab firewall)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="skip the interactive confirmation prompt",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=900,
        help="maximum seconds to wait for the commit job (default: 900)",
    )
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be greater than zero")

    try:
        settings = load_settings(ENV_FILE)
        run(settings, insecure=args.insecure, yes=args.yes, timeout=args.timeout)
    except (OSError, ScriptError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
