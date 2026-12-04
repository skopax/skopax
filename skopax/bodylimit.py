import logging
from collections.abc import Awaitable, Callable

from skopax.errkind import kind

log = logging.getLogger('skopax.bodylimit')

MIB = 1024 * 1024
DEFAULT_MAX = 2 * MIB
CAPS = (('/mcp', 4 * MIB),)
LENGTH_DIGITS = 12

Scope = dict
Refuse = Callable[[Scope], Callable[..., Awaitable[None]]]


def limit_for(path: str, default: int = DEFAULT_MAX, caps: tuple[tuple[str, int], ...] = CAPS) -> int:
    for prefix, cap in caps:
        if path == prefix or path.startswith(prefix + '/'):
            return cap
    return default


def declared_length(scope: Scope) -> int | None:
    found = None
    for name, value in scope.get('headers') or ():
        if name != b'content-length':
            continue
        text = value.decode('latin-1').strip()
        size = int(text) if text.isascii() and text.isdigit() and len(text) <= LENGTH_DIGITS else 10 ** LENGTH_DIGITS
        found = size if found is None else max(found, size)
    return found


class BodyLimit:
    def __init__(self, app, refuse: Refuse, default: int = DEFAULT_MAX, caps: tuple[tuple[str, int], ...] = CAPS):
        self.app = app
        self.refuse = refuse
        self.default = default
        self.caps = caps

    async def __call__(self, scope, receive, send) -> None:
        if scope['type'] != 'http':
            await self.app(scope, receive, send)
            return
        limit = limit_for(scope.get('path', ''), self.default, self.caps)
        declared = declared_length(scope)
        if declared is not None and declared > limit:
            await self.refuse(scope)(scope, receive, send)
            return
        state = {'total': 0, 'cut': False, 'started': False}

        async def guarded_receive():
            if state['cut']:
                return {'type': 'http.disconnect'}
            message = await receive()
            if message['type'] != 'http.request':
                return message
            state['total'] += len(message.get('body') or b'')
            if state['total'] <= limit:
                return message
            if not state['started']:
                state['started'] = True
                await self.refuse(scope)(scope, receive, send)
            state['cut'] = True
            return {'type': 'http.disconnect'}

        async def guarded_send(message):
            if state['cut']:
                return
            if message['type'] == 'http.response.start':
                state['started'] = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except Exception as e:
            if not state['cut']:
                raise
            log.warning('a request cut for its size ended with an error: %s', kind(e))
