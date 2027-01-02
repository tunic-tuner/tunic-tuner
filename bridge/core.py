"""Applies color requests: writes to the game, then records them in the state."""
import threading

from .state import State


class Core:
    def __init__(self, ra, sail=None, state=None, azahar=None, pj64=None, lichii=None):
        self.ra, self.sail, self.azahar, self.pj64, self.lichii = ra, sail, azahar, pj64, lichii
        self.state = state or State()
        self.lock = threading.Lock()   # keeps the state in the same order as the writes

    def has_target(self, target):
        return (target == 'retroarch' or (target == 'soh' and bool(self.sail))
                or (target == 'azahar' and bool(self.azahar)) or (target == 'pj64' and bool(self.pj64))
                or (target == 'lichii' and bool(self.lichii)))

    def apply(self, colors, target='retroarch', parts=None):
        """colors: {tunic: 'rrggbb'} from bridge.colors; target: 'retroarch', 'soh' (needs Sail), 'azahar', 'pj64' or 'lichii'.
        parts: {tunic: {part: 'rrggbb'}} from bridge.colors.parse_parts, for 'lichii' only.

        Raises oot3d.NotSupported (nothing recorded) when Azahar, RetroArch or Lichii runs a game that cannot take
        colors, or RetroArch cannot be asked which game it runs."""
        if not self.has_target(target):
            raise ValueError('unknown target: %r' % target)
        if parts and target != 'lichii':
            raise ValueError('parts are for target=lichii only')
        if not colors and not parts:
            return
        with self.lock:
            if target == 'soh':
                self.sail.set(colors)
            elif target == 'pj64':
                self.pj64.set(colors)
            elif target == 'azahar':
                self.azahar.write_colors(colors)
            elif target == 'lichii':
                colors = self.lichii.apply(colors, parts)
            else:
                self.ra.write_colors(colors)
            self.state.update(colors, target, parts)

    def restore(self, target='soh'):
        """The game's own colors again: 'soh', 'azahar', 'pj64' or 'lichii' (RetroArch has no way to ask for that)."""
        if target not in ('soh', 'azahar', 'pj64', 'lichii') or not self.has_target(target):
            raise ValueError('restore is for target=soh, azahar, pj64 or lichii')
        with self.lock:
            {'soh': self.sail, 'azahar': self.azahar, 'pj64': self.pj64, 'lichii': self.lichii}[target].restore()
            self.state.restore(target)
