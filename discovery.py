"""Discover legacy ADB listeners on directly connected Windows home networks."""

import ipaddress
import json
import socket
import struct
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor


ADAPTERS = """
$ErrorActionPreference = 'Stop'
$rows = @(foreach ($net in Get-NetIPConfiguration) {
    if ($net.NetAdapter.Status -ne 'Up' -or
        $net.NetAdapter.MediaType -notin @('802.3', 'Native 802.11') -or
        !($net.NetAdapter.HardwareInterface -or $net.IPv4DefaultGateway)) { continue }
    foreach ($ip in $net.IPv4Address) {
        $neighbors = @(Get-NetNeighbor -AddressFamily IPv4 -InterfaceIndex $net.InterfaceIndex |
            Where-Object State -in @('Reachable','Stale','Delay','Probe','Permanent') |
            Select-Object -ExpandProperty IPAddress)
        @{ address=$ip.IPAddress; prefix=$ip.PrefixLength; neighbors=$neighbors }
    }
})
ConvertTo-Json -Compress -InputObject $rows
"""
PRIVATE = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def lan_hosts(adapters):
    hosts = set()
    own = set()
    for row in adapters:
        interface = ipaddress.IPv4Interface(f"{row['address']}/{row['prefix']}")
        own.add(interface.ip)
        if not any(interface.network.subnet_of(net) for net in PRIVATE):
            continue
        nearby = interface.network
        if nearby.prefixlen < 22:
            nearby = ipaddress.IPv4Network((interface.ip, 24), strict=False)
        hosts.update(nearby.hosts())
        for value in row['neighbors']:
            ip = ipaddress.IPv4Address(value)
            if ip in interface.network and ip not in (interface.network.network_address, interface.network.broadcast_address):
                hosts.add(ip)
    return sorted(map(str, hosts - own))


def adb_listener(host):
    # Identify adbd by its greeting. Authentication and selection belong to the user.
    command = int.from_bytes(b"CNXN", "little")
    banner = b"host::\0"
    hello = struct.pack("<6I", command, 0x01000000, 4096, len(banner), sum(banner), command ^ 0xffffffff)
    try:
        with socket.create_connection((host, 5555), timeout=0.45) as sock:
            sock.sendall(hello + banner)
            with sock.makefile("rb") as stream:
                header = stream.read(24)
            if len(header) == 24:
                cmd, _, _, size, _, magic = struct.unpack("<6I", header)
                return header[:4] in (b"CNXN", b"AUTH", b"STLS") and magic == cmd ^ 0xffffffff and size <= 4096
    except OSError:
        pass
    return False


class LanDiscovery:
    def __init__(self):
        self.lock = threading.Lock()
        self.busy = False
        self.finished = float("-inf")
        self.found = []

    def snapshot(self, devices, refresh=False):
        known = {row["id"] for row in devices}
        with self.lock:
            if not self.busy and time.monotonic() - self.finished >= (5 if refresh else 45):
                self.busy = True
                threading.Thread(target=self._scan, args=(known,), daemon=True).start()
            return {"devices": devices + [row for row in self.found if row["id"] not in known],
                    "searching": self.busy}

    def _scan(self, known):
        found = []
        try:
            out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ADAPTERS],
                                 capture_output=True, check=True, timeout=15, creationflags=subprocess.CREATE_NO_WINDOW)
            hosts = [host for host in lan_hosts(json.loads(out.stdout)) if host + ":5555" not in known]
            with ThreadPoolExecutor(max_workers=24) as pool:
                for host, matches in zip(hosts, pool.map(adb_listener, hosts)):
                    if matches:
                        found.append(dict(id=host + ":5555", model="", serial="", state="discovered",
                                          compatible=False, connection="network"))
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        finally:
            with self.lock:
                self.found, self.finished, self.busy = found, time.monotonic(), False
