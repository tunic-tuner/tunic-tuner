"""The colors currently applied, per tunic, and the game they went to. Latest wins."""
import sys, threading, traceback

from .colors import merge_parts


class State:
    def __init__(self):
        self.lock = threading.RLock()   # held while notifying, so listeners see changes in order
        self.colors = {}                # tunic -> 'rrggbb' (lower case); absent = not set by us
        self.parts = {}                 # tunic -> {part: 'rrggbb'} (the Remake in Lichii only)
        self.target = None              # 'retroarch' | 'soh' | 'azahar' | 'pj64' | 'lichii' | None
        self.listeners = []

    def snapshot(self):
        with self.lock:
            out = {'target': self.target, 'colors': dict(self.colors)}
            if self.parts:              # only when set, so plain tunic colors look as they always did
                out['parts'] = {t: dict(p) for t, p in self.parts.items()}
            return out

    def subscribe(self, listener):
        """listener(snapshot) runs after every change, on the changing thread: keep it quick.

        Returns a function that unsubscribes."""
        with self.lock:
            self.listeners.append(listener)

        def unsubscribe():
            with self.lock:
                if listener in self.listeners:
                    self.listeners.remove(listener)
        return unsubscribe

    def update(self, colors, target, parts=None):
        parts = parts or {}
        with self.lock:
            new = dict(self.colors, **{k: v.lower() for k, v in colors.items()})
            new_parts = dict(self.parts)
            for t in set(colors) | set(parts):
                given = parts.get(t)
                given = given and {k: v.lower() for k, v in given.items()}
                _, new_parts[t] = merge_parts(None, new_parts.get(t, {}), colors.get(t),
                                              given if t in parts else None)
                if not new_parts[t]:
                    del new_parts[t]
            self._set(new, target, new_parts)

    def restore(self, target):
        """`target` went back to its own colors. Colors that went to another game stay."""
        with self.lock:
            if self.target == target:
                self._set({}, target, {})

    def _set(self, colors, target, parts):
        if colors == self.colors and target == self.target and parts == self.parts:
            return
        self.colors, self.target, self.parts = colors, target, parts
        for listener in list(self.listeners):
            try:
                listener(self.snapshot())
            except Exception:   # a broken listener must not fail the color request
                traceback.print_exc(file=sys.stderr)
