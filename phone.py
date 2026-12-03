"""Opt-in LAN access to the browser wizard."""

import ipaddress
import socket
import threading
from http.server import ThreadingHTTPServer
from socketserver import TCPServer

import segno


LAN_RANGES = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")))


def is_lan(address):
    try:
        ip = ipaddress.IPv4Address(address)
    except ValueError:
        return False
    return any(ip in prefix for prefix in LAN_RANGES)


def local_interfaces(toolkit):
    addresses = []
    try:
        targets = [row["id"].partition(":")[0] for row in toolkit.devices()
                   if row.get("compatible") and row["connection"] == "network"]
    except (RuntimeError, OSError):
        targets = []
    # Asking the OS for the route sends no packets. Prefer the LAN that reaches the box.
    for target in (*targets, "192.0.2.1"):
        if target != "192.0.2.1" and not is_lan(target):
            continue
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect((target, 9))
                addresses.append(probe.getsockname()[0])
        except OSError:
            continue
    try:
        addresses.extend(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return list(dict.fromkeys(ip for ip in addresses if is_lan(ip)))


class PhoneServer(ThreadingHTTPServer):
    def server_bind(self):
        # A numeric LAN address works even when Windows cannot reverse-resolve the interface.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def __init__(self, desktop, address, handler):
        self.app = desktop
        super().__init__((address, 0), handler)
        self.origin = f"http://{address}:{self.server_port}"

    def verify_request(self, request, client_address):
        return is_lan(client_address[0])


class PhoneAccess:
    def __init__(self, desktop, handler):
        self.desktop = desktop
        self.handler = handler
        self.lock = threading.Lock()
        self.listener = None

    def _close(self):
        listener = self.listener
        if listener is not None:
            self.listener = None
            listener.shutdown()
            listener.server_close()

    def stop(self):
        with self.lock:
            self._close()

    def start(self, requested=None):
        addresses = local_interfaces(self.desktop.toolkit)
        if not addresses:
            raise ValueError("Подключите компьютер к домашней сети по Wi-Fi или Ethernet и повторите.")
        if requested is not None and requested not in addresses:
            raise ValueError("Сетевой адрес ПК изменился. Откройте подключение с телефона ещё раз.")
        with self.lock:
            current = self.listener.server_address[0] if self.listener else None
            address = requested or (current if current in addresses else addresses[0])
            if address != current:
                self._close()
                self.listener = PhoneServer(self.desktop, address, self.handler)
                threading.Thread(target=self.listener.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()
            url = self.listener.origin + "/"
            qr = segno.make_qr(url).png_data_uri(scale=5)
            return dict(url=url, address=address, addresses=addresses, qr=qr)
