# Palo Alto EVPN-VXLAN Lab

This Containerlab project models a small multi-pod data-center fabric with a
Palo Alto firewall at the edge. It is intended for learning and experimentation,
not as a production-ready reference design.

## What the lab demonstrates

- Two ISP routers connected to the Palo Alto firewall. Firewall has a BGP session with the two ISP, getting default route from both. ECMP is being used, to use both at the same time.
- Four leaf switches connected redundantly to pairs of Arista cEOS spines.
- Two super-spines provide inter-pod transit and connect the fabric to the
  firewall.
- An OSPF Layer 3 underlay provides reachability between switch loopbacks.
- MP-BGP EVPN distributes VXLAN endpoint reachability.
- VLAN 10 and VLAN 20 are carried as VXLAN segments (VNIs 10010 and 10020).
- The firewall provides the default gateway for both client VLANs, so traffic
  between VLAN 10 and VLAN 20 is routed and inspected by firewall policy.

Client placement:

| Client | Leaf | VLAN | Example address | Example gateway |
|---|---|---:|---|---|
| client1 | leaf1 | 10 | `10.10.10.11/24` | `10.10.10.1` |
| client2 | leaf2 | 20 | `10.20.20.12/24` | `10.20.20.1` |
| client3 | leaf3 | 10 | `10.10.10.13/24` | `10.10.10.1` |
| client4 | leaf4 | 20 | `10.20.20.14/24` | `10.20.20.1` |

Client1 and client3 share VLAN 10 and can communicate over the overlay without
being routed through the firewall. The same applies to client2 and client4 on
VLAN 20. The firewall inspects traffic between the two VLANs.

## Files

- `palo-dual-isp-simple.clab.yml` — Containerlab topology, cabling, management
  addresses, and client interface startup commands.
- `palo-dual-isp-simple.clab.yml.annotations.json` — topology diagram layout.
- `palo-dual-isp-simple-configs/leaf*.cfg` — intended leaf configurations.
- `palo-dual-isp-simple-configs/spine*.cfg` — intended spine configurations.
- `palo-dual-isp-simple-configs/superspine*.cfg` — intended super-spine
  configurations, including the firewall-facing MLAG pair.
- `palo-dual-isp-simple-configs/firewall.xml` — **not included in this public
  repository**; see the firewall configuration section below.
- `configs/` and `clab-palo-dual-isp-simple/` — generated runtime state and
  configuration snapshots; excluded from publication.
- `mcp-lab-server/` — Python MCP server for inspecting and managing devices in
  the lab; see its [README](./mcp-lab-server/README.md).

The EOS `.cfg` files are configuration references and are not currently
attached to the switch nodes through `startup-config` in the topology. Apply
them to the switches or configure the topology to load them as appropriate for
your workflow.

## Requirements

- Containerlab and Docker.
- Arista cEOS image `ceos:4.35.4M`, available locally and licensed for your use.
- Palo Alto PA-VM image `vrnetlab/paloalto_pa-vm:11.1.2` and any required
  license.
- Sufficient host resources for the virtual firewall and ten cEOS switches.

## Firewall XML and credentials

The topology refers to
`palo-dual-isp-simple-configs/firewall.xml` as the firewall's
`startup-config`. The exported XML in the working lab contains password hashes,
so it is deliberately excluded from this public repository.

Before deploying, provide your own firewall XML at that path, or update the
`startup-config` path in the topology to point to a local file. Do not commit
firewall exports, password hashes, API keys, private keys, or certificates.
After making changes on a running firewall, commit them in PAN-OS and export the
configuration to your protected local file if you want to use it on a later
deployment.

The firewall configuration should provide tagged VLAN 10 and VLAN 20 gateways
on the aggregate interface and security policies for the traffic you intend to
allow. The superspine pair carries both VLANs on the firewall-facing LACP
port-channel.

## Deploy and verify

After supplying the local firewall XML and making sure the required images are
available:

```bash
containerlab deploy -t palo-dual-isp-simple.clab.yml
```

The topology's client `exec` commands configure `eth1` addresses and default
routes on deployment. The management interfaces remain on `eth0`.

Useful checks on the switches include:

```text
show ip ospf neighbor
show ip route <remote-loopback>
show bgp evpn summary
show bgp evpn route-type imet
show vxlan vni
show vxlan vtep
show vxlan address-table
show mlag
```

Generate client traffic before expecting remote MAC addresses in the VXLAN
address table. VLAN 10-to-VLAN 20 testing also requires the firewall interfaces,
routes, and security policy to be configured and committed.

## MCP device-management server

The optional Python server in `mcp-lab-server/` exposes the lab inventory and
device operations to MCP-compatible clients. It reads supported devices and
their management addresses from the Containerlab topology.

Available tools:

- `list_devices` and `get_device_info` report the supported devices and their
  management addresses.
- `run_show_command` runs operational/show commands.
- `run_commands` sends an ordered list of commands when called with
  `confirm=true`.
- `configure_device` applies configuration lines with platform-specific
  command handling; it also requires `confirm=true`. Cisco IOL and EOS can use
  `write memory` when requested. PAN-OS changes are not committed automatically:
  provide the intended `commit` command explicitly.

Supported platforms and transports:

- Cisco IOL: SSH.
- Arista cEOS: SSH or eAPI; `auto` prefers eAPI for show commands and can fall
  back to SSH.
- Palo Alto PAN-OS: SSH or XML API.

The server supports local stdio transport by default, Streamable HTTP, and
legacy SSE. Follow `mcp-lab-server/README.md` for setup, `.env` credentials,
transport configuration, and MCP client examples.

**Security:** configuration tools can change devices. The `confirm=true`
parameter is an execution guard, not user authentication or authorization.
`run_show_command` does not validate command semantics, so use it only for
operational/read-only commands. Prefer stdio for local use. The HTTP/SSE modes
do not add authentication in this project; HTTP binds to loopback by default.
Do not expose them to untrusted networks. Use a trusted network and an
authenticated access layer if remote access is needed. Keep real credentials
in the ignored local `.env` file. SSH host keys are automatically accepted,
and HTTPS certificate verification is disabled by default; review these
settings before connecting outside an isolated lab.
