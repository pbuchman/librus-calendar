"""Run the application behind Tailscale Serve on a protected Unix socket."""

from contextlib import contextmanager
import os
from pathlib import Path
import socket
import stat

from .config import ConfigurationError


_SOCKET_SCOPE = object()
DEFAULT_SOCKET = Path('/run/librus-calendar-dev-web/web.sock')


def _check_path_parent(path, uid):
    parent = path.parent
    if not path.is_absolute() or parent.resolve(strict=True) != parent:
        raise ValueError('unsafe socket parent')
    info = parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
        raise ValueError('socket directory must be private')


def socket_identity(path, uid):
    _check_path_parent(path, uid)
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError('unsafe Unix socket')
    return info.st_dev, info.st_ino


@contextmanager
def unix_listener(path, uid):
    _check_path_parent(path, uid)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    identity = None
    try:
        # The private directory guards access between bind and chmod.
        listener.bind(str(path))
        prior = path.lstat()
        identity = prior.st_dev, prior.st_ino
        path.chmod(0o600)
        if socket_identity(path, uid) != identity:
            raise ValueError('socket changed during bind')
        listener.listen(socket.SOMAXCONN)
        yield listener, identity
    finally:
        listener.close()
        if identity is not None:
            try:
                current = path.lstat()
                if (current.st_dev, current.st_ino) == identity:
                    path.unlink()
            except FileNotFoundError:
                pass


def mark_unix_requests(app, path, uid, identity):
    async def marked(scope, receive, send):
        if scope['type'] == 'http' and scope.get('client') is None:
            try:
                bound = socket_identity(path, uid) == identity
            except (OSError, ValueError):
                bound = False
            if bound:
                scope = {**scope, 'librus.unix_listener': _SOCKET_SCOPE}
        await app(scope, receive, send)
    return marked


def is_unix_request(request):
    return request.scope.get('librus.unix_listener') is _SOCKET_SCOPE and request.client is None


def unix_serve_authority(request):
    # Tailscale Serve sends localhost as the Unix upstream Host and forwards
    # the HTTPS authority separately.
    if (not is_unix_request(request) or request.headers.getlist('host') != ['localhost']
            or request.headers.getlist('x-forwarded-proto') != ['https']
            or request.headers.getlist('tailscale-funnel-request')):
        return ''
    forwarded = request.headers.getlist('x-forwarded-host')
    return forwarded[0] if len(forwarded) == 1 else ''


def main():
    import uvicorn
    from .instance import create_instance_web

    uid = os.geteuid()
    if not uid or uid != os.getuid():
        raise ConfigurationError('unix_web_requires_unprivileged_uid')
    path = Path(os.environ.get('LIBRUS_WEB_SOCKET') or DEFAULT_SOCKET)
    os.environ['LIBRUS_WEB_SOCKET'] = str(path)
    with unix_listener(path, uid) as (listener, identity):
        app = mark_unix_requests(create_instance_web(), path, uid, identity)
        config = uvicorn.Config(app, workers=1, proxy_headers=False, access_log=False)
        uvicorn.Server(config).run(sockets=[listener])


if __name__ == '__main__':
    # The launcher and web middleware must share the ASGI sentinel.
    from app.dev_socket import main as launch
    launch()
