"""A stand-in for the network, for tests of requests to customer-supplied hosts.

Names resolve from a table. Every connection that `api.utils.safe_requests`
opens lands on a local server instead, which answers by Host header, and the
address the client meant to dial is recorded. So a test can say which names
were looked up, which addresses were connected to, and what was sent.

Nothing leaves the machine: a name that isn't in the table doesn't resolve, and
a connection to anything but the local servers fails the test.
"""

import datetime
import ipaddress
import socket
import ssl
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

REAL_GETADDRINFO = socket.getaddrinfo
REAL_CONNECT = socket.socket.connect


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _serve(self):
        network = self.server.network
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        host = self.headers.get("Host", "")
        name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        name = name.strip("[]")
        network.requests.append(
            {
                "method": self.command,
                "host": host,
                "path": self.path,
                "headers": dict(self.headers),
                "body": body,
            }
        )

        route = network.routes.get(name, (599, {}, b"no such host in this test"))
        status, headers, payload = route(self) if callable(route) else route
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_LIST = _serve

    def log_message(self, *args):
        pass


def _certificate(hostnames):
    """A CA and a certificate it signed for `hostnames`, as PEM files."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = datetime.datetime.now(datetime.timezone.utc)

    def build(subject, issuer, public_key, signing_key, extensions):
        builder = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)]))
            .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, issuer)]))
            .public_key(public_key)
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
        )
        for extension, critical in extensions:
            builder = builder.add_extension(extension, critical)
        return builder.sign(signing_key, hashes.SHA256())

    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = build(
        "Test CA",
        "Test CA",
        ca_key.public_key(),
        ca_key,
        [
            (x509.BasicConstraints(ca=True, path_length=None), True),
            (
                x509.KeyUsage(
                    digital_signature=True,
                    key_cert_sign=True,
                    crl_sign=True,
                    content_commitment=False,
                    key_encipherment=False,
                    data_encipherment=False,
                    key_agreement=False,
                    encipher_only=False,
                    decipher_only=False,
                ),
                True,
            ),
            (x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False),
        ],
    )
    key = ec.generate_private_key(ec.SECP256R1())
    certificate = build(
        hostnames[0],
        "Test CA",
        key.public_key(),
        ca_key,
        [
            (
                x509.SubjectAlternativeName([x509.DNSName(h) for h in hostnames]),
                False,
            ),
            (x509.BasicConstraints(ca=False, path_length=None), True),
            (
                x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                False,
            ),
        ],
    )

    def write(*chunks):
        file = tempfile.NamedTemporaryFile(suffix=".pem", delete=False)
        file.write(b"".join(chunks))
        file.close()
        return file.name

    pem = serialization.Encoding.PEM
    ca_path = write(ca.public_bytes(pem))
    chain_path = write(
        certificate.public_bytes(pem),
        key.private_bytes(
            pem,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        ),
    )
    return ca_path, chain_path


class FakeNetwork:
    """See the module docstring.

    dns:    name -> an address, a list of addresses, or a function returning
            either (called on every lookup, e.g. to change the answer).
    routes: Host header -> (status, headers, body), or a function of the
            request handler returning that.
    tls:    hostnames the HTTPS server has a certificate for. `ca_bundle` is
            the CA to verify it with.
    """

    def __init__(self, dns=None, routes=None, tls=()):
        self.dns = dict(dns or {})
        self.routes = dict(routes or {})
        self.lookups = []
        self.dialled = []
        self.dial_timeouts = []
        self.requests = []
        self.sni = []
        self.ca_bundle = None

        self._servers = [self._start_server()]
        self.port = self._servers[0].server_address[1]
        self.tls_port = None
        if tls:
            self.ca_bundle, chain = _certificate(list(tls))
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(chain)
            context.sni_callback = lambda sock, name, ctx: self.sni.append(name)
            self._servers.append(self._start_server(context))
            self.tls_port = self._servers[1].server_address[1]

    def _start_server(self, tls_context=None):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        server.daemon_threads = True
        server.network = self
        if tls_context:
            server.socket = tls_context.wrap_socket(server.socket, server_side=True)
        # A short poll, so that closing the server doesn't hold each test up
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        return server

    def close(self):
        for server in self._servers:
            server.shutdown()
            server.server_close()

    # What the patches below call

    def getaddrinfo(self, host, port, family=0, type=0, proto=0, flags=0):
        self.lookups.append(host)
        answer = self.dns.get(str(host).rstrip(".").lower())
        if callable(answer):
            answer = answer()
        if answer is None:
            # IP addresses resolve to themselves, other names don't resolve
            return REAL_GETADDRINFO(
                host, port, family, type, proto, flags | socket.AI_NUMERICHOST
            )

        addresses = []
        for address in [answer] if isinstance(answer, str) else answer:
            if ipaddress.ip_address(address).version == 6:
                sockaddr = (address, port or 0, 0, 0)
                addresses.append((socket.AF_INET6, socket.SOCK_STREAM, 6, "", sockaddr))
            else:
                sockaddr = (address, port or 0)
                addresses.append((socket.AF_INET, socket.SOCK_STREAM, 6, "", sockaddr))
        return addresses

    def dial(self, family, socktype, proto, sockaddr, timeout, *args):
        """Record where safe_requests meant to connect, and connect to the
        local server instead."""
        self.dialled.append((sockaddr[0], sockaddr[1]))
        self.dial_timeouts.append(timeout)
        port = self.tls_port if sockaddr[1] == 443 and self.tls_port else self.port
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(5)
        sock.connect(("127.0.0.1", port))
        return sock

    def connect(self, sock, address):
        """Any other connection, e.g. by a client that isn't safe_requests, may
        only go to the local servers."""
        ports = {server.server_address[1] for server in self._servers}
        if address[0] != "127.0.0.1" or address[1] not in ports:
            self.dialled.append((address[0], address[1]))
            raise AssertionError(f"A test tried to connect to {address}")
        return REAL_CONNECT(sock, address)

    def hosts(self):
        """The Host header of each request the servers received."""
        return [request["host"] for request in self.requests]


@contextmanager
def fake_network(dns=None, routes=None, tls=()):
    network = FakeNetwork(dns, routes, tls)

    def connect(sock, address):
        return network.connect(sock, address)

    try:
        with patch("socket.getaddrinfo", side_effect=network.getaddrinfo), patch(
            "api.utils.safe_requests._dial", side_effect=network.dial
        ), patch.object(socket.socket, "connect", connect):
            yield network
    finally:
        network.close()
