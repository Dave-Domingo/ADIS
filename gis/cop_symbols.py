"""SVG map symbols for the COP layers, embedded in the QGIS project (no files to ship).

Units use the MIL-STD-2525 / APP-6 friendly frame (blue-filled rectangle) with a simplified function icon;
incident facilities follow the ICS / NAPSG look (staging "S", helispot "H", shelter house, POD box);
infrastructure uses plain pictograms. Simplified for screen legibility, not a certified symbol set.
"""

import base64

FRIEND, INK = "#80e0ff", "#000"


def _svg(body, w=100, h=100):
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">{body}</svg>'


def _text(t, size, x=50, y=50, fill=INK):
    return (f'<text x="{x}" y="{y}" font-family="Arial" font-weight="bold" font-size="{size}" fill="{fill}" '
            f'text-anchor="middle" dominant-baseline="central">{t}</text>')


def _unit(icon):  # friendly frame, 3:2
    return _svg(f'<rect x="4" y="4" width="142" height="92" fill="{FRIEND}" stroke="{INK}" stroke-width="6"/>{icon}',
                150, 100)


UNITS = {
    "Engineer": _unit('<path d="M42 70 V34 H108 V70 M75 34 V70" fill="none" stroke="#000" stroke-width="7"/>'),
    "Medical": _unit('<path d="M75 7 V93 M7 50 H143" stroke="#000" stroke-width="7"/>'),
    "USAR": _unit(_text("SAR", 40, 75, 52)),
    "Law enforcement": _unit(_text("LE", 44, 75, 52)),
    "Utility": _unit('<path d="M84 12 L52 56 H74 L64 90 L100 42 H78 Z" fill="#000"/>'),
    "Aviation": _unit('<path d="M35 30 L75 50 L35 70 Z M115 30 L75 50 L115 70 Z" fill="#000"/>'
                      '<path d="M75 22 V78" stroke="#000" stroke-width="6"/>'),
}

FACILITIES = {
    "EOC": _svg('<rect x="4" y="4" width="92" height="92" rx="14" fill="#1f3a93" stroke="#fff" stroke-width="6"/>'
                + _text("EOC", 34, fill="#fff")),
    "ICP": _svg('<rect x="6" y="6" width="88" height="88" fill="#fff" stroke="#000" stroke-width="6"/>'
                '<path d="M94 6 V94 H6 Z" fill="#c0392b"/><rect x="6" y="6" width="88" height="88" fill="none" '
                'stroke="#000" stroke-width="6"/>'),
    "Staging area": _svg('<circle cx="50" cy="50" r="44" fill="#f1c40f" stroke="#000" stroke-width="6"/>'
                         + _text("S", 54)),
    "Helispot": _svg('<circle cx="50" cy="50" r="44" fill="#fff" stroke="#000" stroke-width="6"/>' + _text("H", 54)),
    "Shelter": _svg('<path d="M50 6 L94 46 H82 V94 H18 V46 H6 Z" fill="#27ae60" stroke="#fff" stroke-width="5"/>'
                    '<rect x="40" y="62" width="20" height="32" fill="#fff"/>'),
    "POD": _svg('<rect x="4" y="4" width="92" height="92" fill="#e67e22" stroke="#fff" stroke-width="6"/>'
                + _text("POD", 32, fill="#fff")),
    "Debris site": _svg('<path d="M50 6 L96 92 H4 Z" fill="#8e5b2a" stroke="#fff" stroke-width="5"/>'
                        + _text("D", 40, y=64, fill="#fff")),
    "Fuel point": _svg('<rect x="4" y="4" width="92" height="92" fill="#424242" stroke="#fff" stroke-width="6"/>'
                       '<path d="M50 18 C50 18 26 48 26 62 A24 24 0 0 0 74 62 C74 48 50 18 50 18 Z" fill="#f1c40f"/>'),
    "Alternate care site": _svg('<circle cx="50" cy="50" r="44" fill="#fff" stroke="#c0392b" stroke-width="7"/>'
                                '<path d="M50 22 V78 M22 50 H78" stroke="#c0392b" stroke-width="16"/>'),
    "Traffic control point": _svg('<path d="M50 4 L96 50 L50 96 L4 50 Z" fill="#f1c40f" stroke="#000" '
                                  'stroke-width="6"/>' + _text("TCP", 26)),
}

INFRASTRUCTURE = {
    "hospital": _svg('<rect x="4" y="4" width="92" height="92" rx="8" fill="#1565c0" stroke="#fff" stroke-width="6"/>'
                     + _text("H", 62, fill="#fff")),
    "fire_station": _svg('<rect x="4" y="4" width="92" height="92" rx="8" fill="#c62828" stroke="#fff" '
                         'stroke-width="6"/><path d="M50 14 C64 34 76 44 76 64 A26 26 0 0 1 24 64 C24 50 34 42 40 30 '
                         'C42 42 46 46 52 48 C54 38 52 26 50 14 Z" fill="#fff"/>'),
    "Police": _svg('<path d="M50 4 L92 18 V48 C92 72 72 88 50 96 C28 88 8 72 8 48 V18 Z" fill="#0d1b4c" '
                   'stroke="#fff" stroke-width="5"/>' + _text("PD", 34, y=50, fill="#fff")),
    "Power substation": _svg('<rect x="4" y="4" width="92" height="92" fill="#fdd835" stroke="#000" '
                             'stroke-width="6"/><path d="M58 12 L28 56 H48 L40 88 L72 42 H52 Z" fill="#000"/>'),
}


CLEARED = _svg('<circle cx="50" cy="50" r="44" fill="#2e7d32" stroke="#fff" stroke-width="6"/>'
               '<path d="M28 52 L44 68 L74 34" fill="none" stroke="#fff" stroke-width="12" stroke-linecap="round" '
               'stroke-linejoin="round"/>')


def data_uri(svg):
    """QGIS accepts embedded SVG as 'base64:<data>'."""
    return "base64:" + base64.b64encode(svg.encode()).decode()
