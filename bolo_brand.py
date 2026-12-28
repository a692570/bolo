"""Bolo visual identity: grey keys, one live orange, Anek Latin, the ब key mark.

Shared colors, typeface and mark drawing for the window, setup, pill and installer.
The mark is a keycap carrying ब, the first letter of बोलो (bolo, "speak").
AppKit imports stay local so runtime-independent tests can import the module.
Coordinates use a 100-unit top-down grid and scale to each native surface.
"""

import os


def _rgb(value):
    return tuple(int(value[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


# One theme per appearance. Every pair is a face and the lip under it, so
# anything pressable reads as a key.
LIGHT = {name: _rgb(value) for name, value in {
    "side": "#dfe2e4", "list": "#eceeef", "page": "#fafbfb", "ink": "#141517",
    "soft": "#4a5055", "rule": "#d3d7da", "field": "#ffffff", "edge": "#a9b0b5",
    "key": "#24272b", "key_lip": "#000000", "key_ink": "#ffffff",
    "button": "#24272b", "button_lip": "#000000", "button_ink": "#ffffff",
    "quiet": "#ffffff", "quiet_lip": "#b3b9bd", "bad": "#a8201a",
    "mark": "#24272b", "mark_lip": "#000000", "mark_ink": "#ffffff",
    "chip": "#e3e6e8",
}.items()}
DARK = {name: _rgb(value) for name, value in {
    "side": "#16181a", "list": "#1c1f21", "page": "#232628", "ink": "#f2f4f5",
    "soft": "#aab1b6", "rule": "#363b3f", "field": "#2c3033", "edge": "#626a70",
    "key": "#383d42", "key_lip": "#0a0b0c", "key_ink": "#ffffff",
    "button": "#f2f4f5", "button_lip": "#8d959b", "button_ink": "#141517",
    "quiet": "#383d42", "quiet_lip": "#0a0b0c", "bad": "#ff9a90",
    "mark": "#f2f4f5", "mark_lip": "#8d959b", "mark_ink": "#141517",
    "chip": "#16181a",
}.items()}

# Orange appears only while the microphone is on.
LIVE = _rgb("#ff6a1a")
LIVE_LIP = _rgb("#b84300")
LIVE_INK = _rgb("#141517")

FONT_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "AnekLatin.ttf")
_FONT = {}

# The app icon's key. Smaller surfaces color the key from their palette.
KEY = (0.141, 0.153, 0.169)
KEY_EDGE = (0.0, 0.0, 0.0)
KEY_LETTER = (1.0, 1.0, 1.0)

# ब from Anek Devanagari (SIL Open Font License), 80 units tall in a 100-unit
# top-down grid. Each contour is closed and starts at its last point; each entry
# is one quadratic curve: control x, control y, end x, end y. Contours overlap,
# so fill with the nonzero rule. src/main.rs holds the same numbers for the
# menu bar icon, and docs/assets/mark.svg draws the same path.
MARK_LETTER = (
    (
        (73.19, 19.9, 63.07, 19.9),
        (63.07, 54.95, 63.07, 90.0),
        (73.19, 90.0, 83.31, 90.0),
        (83.31, 54.95, 83.31, 19.9),
    ),
    (
        (76.84, 24.99, 93.95, 24.99),
        (93.41, 17.5, 92.88, 10.0),
        (75.77, 10.0, 58.66, 10.0),
        (59.2, 17.5, 59.74, 24.99),
    ),
    (
        (47.3, 24.99, 87.47, 24.99),
        (86.96, 17.5, 86.45, 10.0),
        (46.25, 10.0, 6.05, 10.0),
        (6.59, 17.5, 7.12, 24.99),
    ),
    (
        (44.34, 60.42, 57.05, 74.03),
        (60.36, 70.6, 63.67, 67.17),
        (51.65, 54.08, 39.62, 40.99),
        (35.62, 43.9, 31.62, 46.81),
    ),
    (
        (13.65, 71.76, 20.84, 78.15),
        (28.04, 84.54, 41.08, 84.54),
        (47.52, 84.54, 51.81, 83.0),
        (56.11, 81.46, 58.65, 78.8),
        (61.18, 76.14, 62.38, 72.77),
        (63.38, 72.77, 64.38, 72.77),
        (63.88, 66.42, 63.38, 60.07),
        (62.15, 64.6, 58.02, 67.08),
        (53.89, 69.57, 46.57, 69.57),
        (39.88, 69.57, 36.48, 66.87),
        (33.08, 64.18, 33.08, 58.35),
        (33.08, 57.93, 33.08, 57.51),
        (33.08, 51.83, 36.33, 49.05),
        (39.58, 46.27, 46.34, 46.27),
        (49.29, 46.27, 51.96, 46.53),
        (54.63, 46.8, 57.2, 47.33),
        (56.49, 40.35, 55.78, 33.38),
        (52.51, 32.57, 49.11, 32.19),
        (45.7, 31.82, 41.74, 31.82),
        (28.05, 31.82, 20.85, 38.34),
        (13.65, 44.86, 13.65, 57.65),
        (13.65, 58.2, 13.65, 58.76),
    ),
)


def theme(dark=False):
    return DARK if dark else LIGHT


def display_font(size, weight=520, width=94):
    """Anek Latin at one weight (100 to 800) and width (75 to 125 percent).

    The file sits beside this module and is read directly, so nothing is
    installed on the Mac. Without it the system font takes over. Each font is
    made once: macOS never frees these, and the pill's process runs for days.
    """
    import CoreText
    from AppKit import NSFont
    from Foundation import NSURL

    if "base" not in _FONT:
        found = CoreText.CTFontManagerCreateFontDescriptorsFromURL(
            NSURL.fileURLWithPath_(FONT_FILE))
        _FONT["base"] = found[0] if found else None
    if _FONT["base"] is None:
        # NSFontWeight runs from -0.8 to 0.8 with 400 at zero.
        return NSFont.systemFontOfSize_weight_(size, max(-0.6, min(0.6, (weight - 400) / 700.0)))
    wanted = (size, weight, width)
    if wanted not in _FONT:
        axes = {0x77676874: weight, 0x77647468: width}  # wght, wdth
        descriptor = CoreText.CTFontDescriptorCreateCopyWithAttributes(
            _FONT["base"], {CoreText.kCTFontVariationAttribute: axes})
        _FONT[wanted] = CoreText.CTFontCreateWithFontDescriptor(descriptor, size, None)
    return _FONT[wanted]


def is_dark(appearance):
    from AppKit import NSAppearanceNameAqua, NSAppearanceNameDarkAqua
    return appearance.bestMatchFromAppearancesWithNames_(
        [NSAppearanceNameAqua, NSAppearanceNameDarkAqua]
    ) == NSAppearanceNameDarkAqua


def native_color(rgb, alpha=1.0):
    from AppKit import NSColor
    return NSColor.colorWithSRGBRed_green_blue_alpha_(*rgb, alpha)


def draw_letter(x, y, size, color, flipped=True):
    """Draw ब alone in a size x size box, using MARK_LETTER."""
    from AppKit import NSBezierPath
    scale = size / 100.0

    def point(px, py):
        return (x + px * scale, y + (py if flipped else 100 - py) * scale)

    path = NSBezierPath.bezierPath()
    for contour in MARK_LETTER:
        ax, ay = contour[-1][2:]
        path.moveToPoint_(point(ax, ay))
        for cx, cy, bx, by in contour:
            path.curveToPoint_controlPoint1_controlPoint2_(
                point(bx, by),
                point(ax + (cx - ax) * 2 / 3, ay + (cy - ay) * 2 / 3),
                point(bx + (cx - bx) * 2 / 3, by + (cy - by) * 2 / 3),
            )
            ax, ay = bx, by
        path.closePath()
    native_color(color).setFill()
    path.fill()


def draw_mark(x, y, size, colors=LIGHT, flipped=True):
    """Draw the ब keycap in a size x size box."""
    from AppKit import NSBezierPath, NSMakeRect
    scale = size / 100.0

    def slab(top, color):
        base = y + (top if flipped else 100 - top - 88) * scale
        native_color(color).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x + 4 * scale, base, 92 * scale, 88 * scale),
            24 * scale, 24 * scale).fill()

    slab(10, colors["mark_lip"])
    slab(2, colors["mark"])
    # The letter is 62.5% of the box, centered on the key's top face.
    lift = 14.75 if flipped else 100 - 14.75 - 62.5
    draw_letter(x + 18.75 * scale, y + lift * scale, size * 0.625, colors["mark_ink"], flipped)
