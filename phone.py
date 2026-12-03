"""Opt-in local listener and single-use pairing for the phone wizard."""

import hmac
import ipaddress
import secrets
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from socketserver import TCPServer

import segno


LAN_RANGES = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16")))
PAIR_SECONDS = 600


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
        self.code = self.ticket = self.token = ""
        self.deadline = 0
        self.attempts = 0

    def _close(self):
        self.code = self.ticket = self.token = ""
        if self.listener is not None:
            self.listener.shutdown()
            self.listener.server_close()
            self.listener = None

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
            self.code = f"{secrets.randbelow(100_000_000):08d}"
            self.ticket = secrets.token_urlsafe(24)
            self.deadline = time.monotonic() + PAIR_SECONDS
            self.attempts = 0
            url = self.listener.origin + "/"
            qr = segno.make_qr(url + "#pair=" + self.ticket).png_data_uri(scale=5)
            return dict(url=url, address=address, addresses=addresses, code=self.code, qr=qr, expiresIn=PAIR_SECONDS)

    def pair(self, listener, data):
        with self.lock:
            if (listener is not self.listener or not self.code or self.attempts >= 8
                    or time.monotonic() >= self.deadline):
                raise ValueError("Откройте новый QR-код на компьютере.")
            self.attempts += 1
            code, ticket = data.get("code"), data.get("ticket")
            correct_code = isinstance(code, str) and hmac.compare_digest(code.encode(), self.code.encode())
            correct_ticket = isinstance(ticket, str) and hmac.compare_digest(ticket.encode(), self.ticket.encode())
            if not (correct_code or correct_ticket):
                raise ValueError("Код не подошёл. Сверьте его с кодом в окне на компьютере.")
            self.ticket = self.code = ""
            self.token = secrets.token_urlsafe(32)
            return self.token

    def authorized(self, listener, token):
        with self.lock:
            return (listener is self.listener and bool(self.token)
                    and hmac.compare_digest(self.token.encode(), token.encode()))
