"""Cache completed media inside the selected project, with bounded HTTPS downloads."""

from contextlib import contextmanager
import http.client
import ipaddress
from pathlib import Path
import socket
import tempfile
from urllib.parse import urljoin, urlsplit
from urllib.request import getproxies, proxy_bypass


MEDIA_LIMIT = 300_000_000
IMAGE_SUFFIXES = {'.png', '.jpg', '.webp', '.gif'}
VIDEO_SUFFIXES = {'.mp4', '.webm'}


def _suffix(kind, header):
    if kind == 'image':
        if header.startswith(b'\x89PNG\r\n\x1a\n'):
            return '.png'
        if header.startswith(b'\xff\xd8\xff'):
            return '.jpg'
        if header[:4] == b'RIFF' and header[8:12] == b'WEBP':
            return '.webp'
        if header[:6] in (b'GIF87a', b'GIF89a'):
            return '.gif'
    elif kind == 'video':
        if header[4:8] in (b'ftyp', b'styp'):
            return '.mp4'
        if header.startswith(b'\x1a\x45\xdf\xa3'):
            return '.webm'
    raise ValueError('供应商返回的文件格式与生成类型不符。')


def cache_dir(project):
    folder = project / 'outputs' / 'media'
    if not folder.resolve().is_relative_to(project.resolve()):
        raise ValueError('项目的 outputs/media 指向项目目录之外。')
    return folder


def cached_file(project, kind, identifier):
    suffixes = IMAGE_SUFFIXES if kind == 'image' else VIDEO_SUFFIXES
    folder = cache_dir(project)
    for suffix in sorted(suffixes):
        file = folder / (identifier + suffix)
        if not file.is_symlink() and file.is_file() and file.stat().st_size:
            return file
    return None


def store(project, kind, identifier, chunks):
    existing = cached_file(project, kind, identifier)
    if existing:
        return existing
    folder = cache_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    if not folder.resolve().is_relative_to(project.resolve()):
        raise ValueError('项目的 outputs/media 指向项目目录之外。')
    chunks = iter(chunks)
    first = next(chunks, b'')
    suffix = _suffix(kind, first)
    destination = folder / (identifier + suffix)
    with tempfile.NamedTemporaryFile(dir=folder, suffix='.part', delete=False) as file:
        temporary = Path(file.name)
        pending = True
        try:
            size = len(first)
            file.write(first)
            for chunk in chunks:
                size += len(chunk)
                if size > MEDIA_LIMIT:
                    raise ValueError('媒体文件超过 300 MB，无法自动缓存。')
                file.write(chunk)
            file.close()
            temporary.replace(destination)
            pending = False
        finally:
            if pending:
                file.close()
                temporary.unlink(missing_ok=True)
    return destination


def _public_connection(url):
    if url.scheme != 'https' or not url.hostname or url.username is not None or url.password is not None or url.port not in (None, 443):
        raise ValueError('媒体下载地址必须是公开的 HTTPS 地址。')
    candidates = socket.getaddrinfo(url.hostname, 443, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(row[4][0]) for row in candidates]
    # Windows proxy clients can reserve RFC 2544 addresses for outbound DNS.
    # In that case use the configured HTTPS proxy to resolve the real hostname.
    fake = ipaddress.ip_network('198.18.0.0/15')
    if addresses and all(address in fake for address in addresses) and not proxy_bypass(url.hostname):
        proxy = urlsplit(getproxies().get('https', ''))
        if proxy.scheme == 'http' and proxy.hostname in {'127.0.0.1', 'localhost', '::1'} and proxy.port:
            connection = http.client.HTTPSConnection(proxy.hostname, proxy.port, timeout=25)
            connection.set_tunnel(url.hostname, 443)
            return connection
    for address in addresses:
        if address.is_global and not address.is_multicast:
            connection = http.client.HTTPSConnection(url.hostname, timeout=25)
            connection._create_connection = lambda _, timeout, source_address, ip=str(address): socket.create_connection(
                (ip, 443), timeout, source_address)
            return connection
    raise ValueError('媒体下载地址没有公开可访问的 IP。')


@contextmanager
def asset_response(link, *, trusted=None, headers=None):
    for _ in range(5):
        url = urlsplit(link)
        origin = (url.scheme, url.hostname, url.port or 443)
        authorized = trusted == origin
        connection = (http.client.HTTPSConnection(url.hostname, url.port, timeout=25) if authorized
                      else _public_connection(url))
        try:
            path = url.path or '/'
            if url.query:
                path += '?' + url.query
            connection.request('GET', path, headers=dict(headers or {}) if authorized else {})
            response = connection.getresponse()
            if response.status in (301, 302, 303, 307, 308) and response.getheader('Location'):
                link = urljoin(link, response.getheader('Location'))
                trusted = None  # Never forward API credentials through redirects.
                continue
            if response.status != 200:
                raise ValueError(f'供应商的媒体下载地址返回 HTTP {response.status}。')
            length = response.getheader('Content-Length', '')
            if length.isdigit() and int(length) > MEDIA_LIMIT:
                raise ValueError('媒体文件超过 300 MB，无法自动缓存。')
            yield response
            return
        except (OSError, http.client.HTTPException) as error:
            raise ValueError('下载媒体文件时连接失败，可稍后重新缓存。') from error
        finally:
            connection.close()
    raise ValueError('媒体下载链接重定向次数过多。')
