import copy
import json
import logging
import threading
import time
from collections.abc import Callable, Collection

from skopax.investigator.flags import REQUESTS, masked_scan
from skopax.investigator.tools import ToolError, check_input
from skopax.investigator.toolset import asked_by
from skopax.messages import msg
from skopax.plugintools import PluginTools, masked, secrets_of, without
from skopax.redact import redact, redact_secrets

log = logging.getLogger('skopax.directtools')

DIRECT_TIMEOUT_S = 30
DIRECT_RUNNING = 8
DIRECT_RUNNING_PER_CALLER = 4
DIRECT_RUNS_PER_HOUR = 10
NAME_SHOWN = 60
NAME_READ_MAX = 200
ARGS_SHOWN = 200
DIRECT_ARGS_MAX = 8192
DIRECT_ERROR_MAX = 2000
DIRECT_ARGS_DEPTH = 32
STUCK_WARN_S = 60
NAME_UNKNOWN = '?'


class NotOffered(LookupError):
    pass


class Busy(Exception):
    pass


def encodable(text: str) -> str:
    return text.encode('utf-8', 'backslashreplace').decode()


def unfit(args: dict) -> str | None:
    waiting: list[tuple[object, int]] = [(args, 1)]
    while waiting:
        value, depth = waiting.pop()
        if isinstance(value, str):
            if encodable(value) != value:
                return msg('direct.args_text')
        elif isinstance(value, (dict, list)):
            if depth > DIRECT_ARGS_DEPTH:
                return msg('direct.args_deep', depth=DIRECT_ARGS_DEPTH)
            inner = [*value, *value.values()] if isinstance(value, dict) else value
            waiting += [(v, depth + 1) for v in inner]
    return None


def oversized(args: dict) -> bool:
    try:
        return len(json.dumps(args, ensure_ascii=False, default=str)) > DIRECT_ARGS_MAX
    except (RecursionError, ValueError):
        return True


class DirectTools:
    def __init__(self, tools: PluginTools, names: Collection[str], clock: Callable[[], float]):
        self.tools, self.names, self.clock = tools, frozenset(names), clock
        self.lock = threading.Lock()
        self.running: dict[object, tuple[str, float]] = {}
        self.warned: float | None = None

    def _take(self, caller: str) -> Callable[[], None]:
        slot = object()
        with self.lock:
            now = time.monotonic()
            full = len(self.running) >= DIRECT_RUNNING or sum(who == caller for who, _ in self.running.values()) >= DIRECT_RUNNING_PER_CALLER
            if full:
                stuck, running = self._stuck_to_report(now), len(self.running)
            else:
                self.running[slot] = (caller, now)
        if full:
            if stuck:
                log.warning('direct calls are blocked by tools that did not finish: %d of %d running', stuck, running)
            raise Busy()

        def free() -> None:
            with self.lock:
                self.running.pop(slot, None)

        return free

    def _stuck_to_report(self, now: float) -> int:
        stuck = sum(now - since > self.tools.timeout for _, since in self.running.values())
        if not stuck or (self.warned is not None and now - self.warned < STUCK_WARN_S):
            return 0
        self.warned = now
        return stuck

    def _secrets(self) -> list[str]:
        return sorted({s for _, found in self.tools.runtime.serving() for i in found for s in secrets_of(i)}, key=len, reverse=True)

    def logged_name(self, name: str) -> str:
        return name if name in self.names else NAME_UNKNOWN

    def shown_name(self, name: str) -> str:
        if len(name) > NAME_READ_MAX:
            return NAME_UNKNOWN
        try:
            plain = ''.join(ch for ch in name if ch.isprintable())
            return redact_secrets(without(plain, self._secrets()))[:NAME_SHOWN]
        except Exception as e:
            log.warning('the name of a direct tool call could not be shown: %s', type(e).__name__)
            return NAME_UNKNOWN

    def shown_args(self, args: dict) -> str:
        if oversized(args):
            return msg('direct.args_unreadable')
        secrets = self._secrets()
        text = json.dumps(masked(args, secrets, images=False), ensure_ascii=False, default=str)
        return encodable(redact_secrets(without(text, secrets)))[:ARGS_SHOWN]

    def _view(self, role: str) -> PluginTools:
        view = copy.copy(self.tools)
        view.allowed = asked_by(role)
        return view

    def _found(self, view: PluginTools, name: str) -> bool:
        found = view.get(name) if name in self.names else None
        return found is not None and found[1].kind == 'read' and not found[1].image

    def hourly_limit(self, role: str, name: str) -> int | None:
        view = self._view(role)
        cap = view.cap(name) if self._found(view, name) else None
        return None if cap is None else cap * DIRECT_RUNS_PER_HOUR

    def offered(self, role: str) -> list[dict]:
        view = self._view(role)
        return [d for d in view.definitions(among=self.names) if self._found(view, d['name'])]

    def call(self, role: str, caller: str, name: str, args: dict) -> dict:
        view = self._view(role)
        if not self._found(view, name):
            raise NotOffered(name)
        scanned = view.scan(name)
        try:
            answer = self._answer(view, caller, name, args)
        except ToolError as e:
            e.shown = encodable(e.text[:DIRECT_ERROR_MAX])[:DIRECT_ERROR_MAX]
            if scanned:
                e.flags = masked_scan(name, e.shown, REQUESTS)
            raise
        if scanned:
            answer['flags'] = masked_scan(name, answer['text'], REQUESTS)
        return answer

    def _answer(self, view: PluginTools, caller: str, name: str, args: dict) -> dict:
        problem = unfit(args) or (msg('direct.args_long', limit=DIRECT_ARGS_MAX) if oversized(args) else None)
        if problem is not None:
            raise ToolError(problem)
        schema = next((d['input_schema'] for d in view.definitions(among=self.names) if d['name'] == name), None)
        if schema is None:
            raise NotOffered(name)
        try:
            check_input(name, args, schema)
        except ToolError as e:
            raise view.refuse_input(name, args, e.args[0], among=self.names) from None
        out = view.call(name, args, self.clock(), rendered=True, among=self.names, finished=self._take(caller))
        if isinstance(out, dict):
            raise ToolError(msg('direct.image'))
        text, rows, cut = out
        return {'tool': name, 'text': encodable(redact(text)), 'rows': rows, 'truncated': cut or view.left_out}
