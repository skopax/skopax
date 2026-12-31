import copy
from collections.abc import Callable, Collection

from skopax.investigator.tools import ToolError, check_input
from skopax.investigator.toolset import asked_by
from skopax.plugintools import PluginTools
from skopax.redact import redact


class NotOffered(LookupError):
    pass


class DirectTools:
    def __init__(self, tools: PluginTools, names: Collection[str], clock: Callable[[], float]):
        self.tools, self.names, self.clock = tools, frozenset(names), clock

    def _view(self, role: str) -> PluginTools:
        view = copy.copy(self.tools)
        view.allowed = asked_by(role)
        return view

    def _found(self, view: PluginTools, name: str) -> bool:
        found = view.get(name) if name in self.names else None
        return found is not None and found[1].kind == 'read' and not found[1].image

    def offered(self, role: str) -> list[dict]:
        view = self._view(role)
        return [d for d in view.definitions(among=self.names) if self._found(view, d['name'])]

    def call(self, role: str, name: str, args: dict) -> dict:
        view = self._view(role)
        if not self._found(view, name):
            raise NotOffered(name)
        schema = next(d['input_schema'] for d in view.definitions(among=self.names) if d['name'] == name)
        try:
            check_input(name, args, schema)
        except ToolError as e:
            raise view.refuse_input(name, args, e.args[0], among=self.names) from None
        text, rows, cut = view.call(name, args, self.clock(), rendered=True, among=self.names)
        return {'tool': name, 'text': redact(text), 'rows': rows, 'truncated': cut}
