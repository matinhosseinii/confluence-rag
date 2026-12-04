from dataclasses import dataclass
import ipaddress
import socket
from urllib.parse import SplitResult, urlsplit


class UnsafeDestination(ValueError):
    pass


@dataclass(frozen=True)
class ResolvedDestination:
    parsed: SplitResult
    addresses: tuple[str, ...]

    @property
    def hostname(self) -> str:
        return self.parsed.hostname or ''

    @property
    def port(self) -> int:
        return self.parsed.port or (443 if self.parsed.scheme == 'https' else 80)


def parsed_destination(url: str, allowed_hosts: list[str], allow_private_dev: bool):
    parsed = urlsplit(url)
    if parsed.scheme not in ({'https', 'http'} if allow_private_dev else {'https'}):
        raise UnsafeDestination('invalid_scheme')
    if not parsed.hostname or parsed.hostname.lower() not in {h.lower() for h in allowed_hosts}:
        raise UnsafeDestination('host_not_allowed')
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise UnsafeDestination('credentials_or_fragment_rejected')
    if parsed.scheme == 'http' and not allow_private_dev:
        raise UnsafeDestination('https_required')
    return parsed


def resolve_destination(url: str, allowed_hosts: list[str], allow_private_dev: bool):
    parsed = parsed_destination(url, allowed_hosts, allow_private_dev)
    try:
        answers = socket.getaddrinfo(parsed.hostname,
                                     parsed.port or (443 if parsed.scheme == 'https' else 80),
                                     type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeDestination('resolution_failed') from exc
    addresses = []
    for answer in answers:
        address = str(ipaddress.ip_address(answer[4][0]))
        if not ipaddress.ip_address(address).is_global and not allow_private_dev:
            raise UnsafeDestination('non_public_address')
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise UnsafeDestination('resolution_failed')
    return ResolvedDestination(parsed=parsed, addresses=tuple(addresses))
