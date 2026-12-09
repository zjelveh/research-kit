"""The tests' loopback-only socket guard, shared by the kit's and lit's conftest (references spec §6; lit spec §10).
In the test process an internet socket can neither resolve a name, connect nor send anywhere but this machine."""
import ipaddress
import socket


def _local(host) -> bool:
    if host is None or host in ("localhost", "localhost.localdomain", b"localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host.decode() if isinstance(host, bytes) else host).split("%")[0]).is_loopback
    except ValueError:
        return False


def _refuse(what):
    raise OSError(f"a test tried to reach the network: {what!r}")


def install(monkeypatch) -> None:
    """Patch socket for one test; monkeypatch undoes it."""
    def by_host(real, at=0):
        def call(*args, **kwargs):
            host = args[at] if len(args) > at else None
            host = host[0] if isinstance(host, tuple) else host
            return real(*args, **kwargs) if _local(host) else _refuse(host)
        return call

    def guarded(real):
        def call(self, *args):
            address = args[-1]
            if self.family in (socket.AF_INET, socket.AF_INET6) and not _local(address[0]):
                _refuse(address)
            return real(self, *args)
        return call

    for name in ("connect", "connect_ex", "sendto"):
        monkeypatch.setattr(socket.socket, name, guarded(getattr(socket.socket, name)))
    for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo"):
        monkeypatch.setattr(socket, name, by_host(getattr(socket, name)))
