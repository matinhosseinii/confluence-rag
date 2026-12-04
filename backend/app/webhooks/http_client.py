import asyncio
import errno
import ipaddress
import socket
import ssl
import threading
from dataclasses import dataclass

from app.webhooks.destination import ResolvedDestination, resolve_destination

MAX_PAYLOAD_BYTES = 16 * 1024
MAX_REQUEST_HEADER_BYTES = 16 * 1024
MAX_RESPONSE_HEADER_BYTES = 64 * 1024
DNS_RESOLUTION_SLOTS = threading.BoundedSemaphore(32)


async def resolve_async(url: str, allowed_hosts: list[str], allow_private_dev: bool):
    """Resolve in a daemon thread that cannot block timeout cleanup or shutdown."""
    if not DNS_RESOLUTION_SLOTS.acquire(blocking=False):
        raise OSError('webhook resolver capacity exhausted')
    loop = asyncio.get_running_loop()
    result = loop.create_future()

    def publish(value=None, error=None):
        if result.done():
            return
        if error is not None:
            result.set_exception(error)
        else:
            result.set_result(value)

    def resolve():
        try:
            value = resolve_destination(url, allowed_hosts, allow_private_dev)
            loop.call_soon_threadsafe(publish, value, None)
        except Exception as exc:
            try:
                loop.call_soon_threadsafe(publish, None, exc)
            except RuntimeError:
                pass
        finally:
            DNS_RESOLUTION_SLOTS.release()

    try:
        threading.Thread(target=resolve, name='webhook-dns', daemon=True).start()
    except BaseException:
        DNS_RESOLUTION_SLOTS.release()
        raise
    return await result


@dataclass(frozen=True)
class WebhookResponse:
    status_code: int
    headers: dict[str, str]


def create_literal_socket(address: str):
    parsed = ipaddress.ip_address(address)
    family = socket.AF_INET6 if parsed.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setblocking(False)
    target = (address, 0, 0, 0) if family == socket.AF_INET6 else (address, 0)
    return sock, target


async def connect_literal(sock: socket.socket, address: str, port: int):
    """Nonblocking connect to a numeric address, without name resolution."""
    target = (address, port, 0, 0) if sock.family == socket.AF_INET6 else (address, port)
    error = sock.connect_ex(target)
    if error in (0, errno.EISCONN):
        return
    if error not in (errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, errno.EINTR):
        raise OSError(error, 'webhook connect failed')
    loop = asyncio.get_running_loop()
    ready = loop.create_future()
    descriptor = sock.fileno()
    def writable():
        loop.remove_writer(descriptor)
        if not ready.done():
            ready.set_result(None)
    loop.add_writer(descriptor, writable)
    try:
        await ready
    finally:
        loop.remove_writer(descriptor)
    error = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
    if error:
        raise OSError(error, 'webhook connect failed')


def request_bytes(destination: ResolvedDestination, payload: bytes,
                  headers: dict[str, str]) -> bytes:
    if len(payload) > MAX_PAYLOAD_BYTES:
        raise ValueError('webhook payload exceeds fixed transport limit')
    path = destination.parsed.path or '/'
    if destination.parsed.query:
        path += '?' + destination.parsed.query
    host = destination.parsed.netloc
    fields = {**headers, 'Host': host, 'Content-Length': str(len(payload)),
              'Connection': 'close'}
    estimated = len(path) + sum(len(name) + len(value) + 4 for name, value in fields.items()) + 32
    if estimated > MAX_REQUEST_HEADER_BYTES:
        raise ValueError('webhook request headers exceed fixed limit')
    lines = [f'POST {path} HTTP/1.1']
    for name, value in fields.items():
        if '\r' in name or '\n' in name or '\r' in value or '\n' in value:
            raise ValueError('invalid webhook HTTP header')
        lines.append(f'{name}: {value}')
    head = ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii')
    if len(head) > MAX_REQUEST_HEADER_BYTES:
        raise ValueError('webhook request exceeds fixed transport limit')
    return head + payload


def parse_response_headers(raw: bytes) -> WebhookResponse:
    if len(raw) > MAX_RESPONSE_HEADER_BYTES:
        raise ValueError('webhook response headers exceed fixed limit')
    lines = raw[:-4].split(b'\r\n')
    parts = lines[0].split(b' ', 2)
    if len(parts) < 2 or not parts[0].startswith(b'HTTP/1.'):
        raise ValueError('invalid webhook HTTP response')
    try:
        status = int(parts[1])
    except ValueError as exc:
        raise ValueError('invalid webhook HTTP response') from exc
    headers = {}
    for line in lines[1:]:
        name, separator, value = line.partition(b':')
        if not separator:
            raise ValueError('invalid webhook HTTP response')
        headers[name.decode('ascii').strip().lower()] = value.decode('latin-1').strip()
    return WebhookResponse(status, headers)


async def open_stream(destination: ResolvedDestination, address: str):
    sock, _ = create_literal_socket(address)
    try:
        await connect_literal(sock, address, destination.port)
        context = ssl.create_default_context() if destination.parsed.scheme == 'https' else None
        arguments = {'sock': sock, 'limit': MAX_RESPONSE_HEADER_BYTES}
        if context:
            arguments.update(ssl=context, server_hostname=destination.hostname)
        reader, writer = await asyncio.open_connection(**arguments)
        return reader, writer
    except BaseException:
        sock.close()
        raise


def abort_writer(writer):
    if writer is not None:
        try:
            writer.transport.abort()
        except Exception:
            pass


class PinnedWebhookClient:
    def __init__(self, settings):
        self.settings = settings

    async def post(self, url: str, content: bytes, headers: dict[str, str]):
        writer = None
        try:
            # One absolute timeout context covers resolution, TCP, TLS, write
            # backpressure and the complete response-header block.
            async with asyncio.timeout(self.settings.webhook_total_timeout_seconds):
                destination = await resolve_async(
                    url, self.settings.webhook_allowed_hosts,
                    self.settings.webhook_allow_private_dev)
                request = request_bytes(destination, content, headers)
                async with asyncio.timeout(self.settings.webhook_connect_timeout_seconds):
                    reader, writer = await open_stream(destination, destination.addresses[0])
                writer.write(request)
                async with asyncio.timeout(self.settings.webhook_write_timeout_seconds):
                    await writer.drain()
                try:
                    async with asyncio.timeout(self.settings.webhook_read_timeout_seconds):
                        raw = await reader.readuntil(b'\r\n\r\n')
                except asyncio.LimitOverrunError as exc:
                    raise ValueError('webhook response headers exceed fixed limit') from exc
                except asyncio.IncompleteReadError as exc:
                    raise ValueError('incomplete webhook HTTP response') from exc
                return parse_response_headers(raw)
        except TimeoutError:
            # Abort before propagating timeout, so the worker cannot release its
            # claim while buffered request bytes are still being transmitted.
            abort_writer(writer)
            raise
        finally:
            if writer is not None:
                try:
                    writer.close()
                except Exception:
                    pass
