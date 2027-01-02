"""The one path every color request goes through (HTTP page now; chat and the app later).

Colors are returned as six hex digits without '#'. Bad input raises ColorError with a message fit to show.
Named colors: pass `names={'blue': '0000ff', ...}` (the list itself belongs to the chat rules).
"""
import re

from .remake_parts import tunic_parts

TUNICS = ('kokiri', 'goron', 'zora')
ALL = 'all'   # same mode: one color on every tunic
# The game's own tunic colors (sTunicColors in the decomp's z_player_lib.c; same bytes in the NTSC-U 1.2 ROM).
# Parts of the Kokiri tunic painted by one weave that tiles (docs/Lichii.md): no color of their own
SHARED_WEAVE = ('sleeves', 'skirt', 'cap')
VANILLA = {'kokiri': '1e691b', 'goron': '641400', 'zora': '003c64'}
HEX6 = re.compile(r'^#?([0-9a-fA-F]{6})$')
HEX3 = re.compile(r'^#?([0-9a-fA-F]{3})$')


class ColorError(ValueError):
    pass


def _digits(value, short):
    """The six digits as typed (case kept), or None if `value` is not a hex color."""
    if not isinstance(value, str):
        return None
    m = HEX6.match(value)
    if m:
        return m.group(1)
    m = HEX3.match(value) if short else None
    return ''.join(c * 2 for c in m.group(1)) if m else None


def normalize_hex(value, names=None):
    """'#RGB', 'rgb', '#RRGGBB', 'rrggbb' or a name from `names` -> 'rrggbb' (lower case)."""
    if isinstance(value, str):
        value = value.strip()
        value = (names or {}).get(value.lower(), value)
    digits = _digits(value, short=True)
    if digits is None:
        raise ColorError('not a color: %r (use #rgb or #rrggbb)' % (value,))
    return digits.lower()


def tunics_for(which=ALL):
    """'kokiri' / 'goron' / 'zora' -> that tunic; 'all' (or None) -> all three."""
    if which is None:
        return TUNICS
    name = which.strip().lower() if isinstance(which, str) else which
    if name == ALL:
        return TUNICS
    if name in TUNICS:
        return (name,)
    raise ColorError('unknown tunic: %r (use %s or %s)' % (which, ', '.join(TUNICS), ALL))


def color_request(color, tunic=ALL, names=None):
    """One request, e.g. ('#f00', 'zora') -> {'zora': 'ff0000'}."""
    h = normalize_hex(color, names)
    return {t: h for t in tunics_for(tunic)}


def parse_body(data):
    """The HTTP body {tunic: '#rrggbb', ...} (any subset) -> {tunic: 'rrggbb'}.

    Stricter than normalize_hex, as the API always was: six digits only, case kept (it is echoed back)."""
    if not isinstance(data, dict):
        raise ColorError('expected an object of tunic: color')
    colors = {}
    for k, v in data.items():
        digits = _digits(v, short=False)
        if k not in TUNICS or digits is None:
            raise ColorError('bad entry: %r' % k)
        colors[k] = digits
    return colors


def parse_parts(data):
    """The HTTP body's "parts": {tunic: {part: '#rrggbb'}} -> {tunic: {part: 'rrggbb'}} (the Remake in Lichii only)."""
    if not isinstance(data, dict):
        raise ColorError('"parts" must be an object of tunic: {part: color}')
    out = {}
    for tunic, entries in data.items():
        if tunic not in TUNICS or not isinstance(entries, dict):
            raise ColorError('"parts" must be an object of tunic: {part: color}, tunics: %s' % ', '.join(TUNICS))
        known, out[tunic] = tunic_parts(tunic), {}
        for part, value in entries.items():
            if tunic == 'kokiri' and part in SHARED_WEAVE:
                raise ColorError('the Kokiri sleeves, skirt and cap share one weave, so %r cannot take its own color: '
                                 'color them with the "kokiri" color' % part)
            if part not in known:
                raise ColorError('unknown part of the %s tunic: %r (its parts: %s)'
                                 % (tunic, part, ', '.join(sorted(known))))
            digits = _digits(value, short=False)
            if digits is None:
                raise ColorError('bad color for the %s %s: use #rrggbb' % (tunic, part))
            out[tunic][part] = digits
    return out


def merge_parts(color, parts, new_color=None, new_parts=None):
    """One tunic's (color, {part: color}) after a request. A new color covers every part, so it clears the parts
    not sent with it; parts alone keep the color and replace the parts."""
    if new_color is not None:
        return new_color, dict(new_parts or {})
    return color, dict(parts if new_parts is None else new_parts)
