from __future__ import annotations

from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any
import os

import yaml


SUPPORTED_KINDS = {"cisco_iol", "arista_ceos", "paloalto_panos"}


@dataclass
class Device:
    name: str
    kind: str
    host: str
    platform: str  # cisco_ios | arista_eos | paloalto_panos
    mgmt_ipv4: str | None = None
    image: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _kind_to_platform(kind: str) -> str:
    mapping = {
        "cisco_iol": "cisco_ios",
        "arista_ceos": "arista_eos",
        "paloalto_panos": "paloalto_panos",
    }
    return mapping.get(kind, kind)


def _default_topology_path() -> Path:
    # mcp-lab-server/mcp_lab_server/inventory.py -> paloalto-labs/
    return Path(__file__).resolve().parents[2] / "palo-dual-isp-simple.clab.yml"


def load_inventory(topology_file: str | os.PathLike[str] | None = None) -> dict[str, Device]:
    """Load devices from a containerlab topology YAML file.

    Only returns network devices we know how to handle (Cisco IOL, Arista cEOS, Palo Alto PAN-OS).
    """
    topo_path = Path(topology_file) if topology_file else Path(os.environ.get("CLAB_TOPOLOGY_FILE", _default_topology_path()))
    if not topo_path.exists():
        raise FileNotFoundError(f"Topology file not found: {topo_path}")

    data = yaml.safe_load(topo_path.read_text()) or {}
    nodes = ((data.get("topology") or {}).get("nodes") or {})
    devices: dict[str, Device] = {}

    for name, node in nodes.items():
        if not isinstance(node, dict):
            continue
        kind = node.get("kind")
        if kind not in SUPPORTED_KINDS:
            continue
        host = node.get("mgmt-ipv4") or node.get("mgmt_ipv4")
        if not host:
            continue
        devices[name] = Device(
            name=name,
            kind=kind,
            host=host,
            platform=_kind_to_platform(kind),
            mgmt_ipv4=host,
            image=node.get("image"),
        )

    return devices


def get_device(name: str, topology_file: str | os.PathLike[str] | None = None) -> Device:
    devices = load_inventory(topology_file)
    # exact match first, then case-insensitive
    if name in devices:
        return devices[name]
    lowered = name.lower()
    for dev_name, dev in devices.items():
        if dev_name.lower() == lowered:
            return dev
    available = ", ".join(sorted(devices))
    raise KeyError(f"Unknown device '{name}'. Available devices: {available}")
