#!/usr/bin/env python3
"""Generate the Bolo app icon as a 1024px PNG.

The icon is the brand mark at full size: a dark keycap carrying ब, with a
darker front edge. No gloss, no gradients, no waveform, no microphone.
Geometry lives in pure functions so tests assert the real mark placement
without importing AppKit. Run under any Python with pyobjc (the DMG build
creates one from the bundled python-build-standalone runtime):

    python3 scripts/make_icon.py --output build/icon/bolo-icon-1024.png
"""

import argparse
import os
import sys

# Shared brand module lives beside the runtime, above these build scripts.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bolo_brand import KEY, KEY_EDGE, KEY_LETTER, MARK_LETTER, draw_letter, native_color

SIZE = 1024
# Geometry constants are defined for the 1024-pixel canvas; render()
# scales them with size so --size 16/32 still produces a valid tile.
CORNER_RADIUS_1024 = 224.0
RECT_INSET_1024 = 16.0

# How much of the canvas the key's front edge shows below its top face.
KEY_EDGE_1024 = 68.0

# draw_letter is called with `size * MARK_GRID_FRACTION`. The letter spans
# these units of its 100-unit grid, so it is half the canvas tall.
MARK_GRID_FRACTION = 0.625
INK_LEFT = min(value for contour in MARK_LETTER for value in (entry[2] for entry in contour))
INK_RIGHT = max(value for contour in MARK_LETTER for value in (entry[2] for entry in contour))
INK_TOP = 10.0
INK_BOTTOM = 90.0


def _mark_scale(size):
    return size * MARK_GRID_FRACTION / 100.0


def mark_origin(size=SIZE):
    """Top-left (x, y) in top-down pixels for the mark's grid origin,
    optically centered: the ink box centers on the key's top face."""
    scale = _mark_scale(size)
    center_x = (INK_LEFT + INK_RIGHT) / 2.0
    center_y = (INK_TOP + INK_BOTTOM) / 2.0
    return (size / 2.0 - center_x * scale, size / 2.0 - KEY_EDGE_1024 * (size / SIZE) / 2.0 - center_y * scale)


def mark_ink_box(size=SIZE):
    """The mark's visible ink box (x, y, w, h) in top-down pixels."""
    scale = _mark_scale(size)
    x, y = mark_origin(size)
    return (
        x + INK_LEFT * scale,
        y + INK_TOP * scale,
        (INK_RIGHT - INK_LEFT) * scale,
        (INK_BOTTOM - INK_TOP) * scale,
    )


def tile_box(size=SIZE):
    """The tile's (x, y, w, h); `y` is the top in top-down pixels."""
    inset = RECT_INSET_1024 * (size / SIZE)
    side = size - 2 * inset
    return (inset, inset, side, side)


def render(size=SIZE):
    """Render the icon into an AppKit bitmap image rep."""
    from AppKit import (
        NSBezierPath,
        NSBitmapImageRep,
        NSGraphicsContext,
        NSMakeRect,
    )

    rep = (
        NSBitmapImageRep.alloc()
        .initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
            None,
            size,
            size,
            8,
            4,
            True,
            False,
            "NSCalibratedRGBColorSpace",
            0,
            32,
        )
    )
    rep.setSize_((size, size))
    context = NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(context)

    scale_geometry = size / SIZE
    inset = RECT_INSET_1024 * scale_geometry
    corner_radius = CORNER_RADIUS_1024 * scale_geometry
    edge = KEY_EDGE_1024 * scale_geometry
    side = size - 2 * inset

    def rounded(x, y, w, h, radius):
        return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x, y, w, h), radius, radius
        )

    # The key: its front edge, then its top face. This context is bottom-up.
    native_color(KEY_EDGE).setFill()
    rounded(inset, inset, side, side - edge, corner_radius).fill()
    native_color(KEY).setFill()
    rounded(inset, inset + edge, side, side - edge, corner_radius).fill()

    origin_x, origin_y = mark_origin(size)
    draw_letter(
        origin_x,
        size - origin_y - size * MARK_GRID_FRACTION,
        size * MARK_GRID_FRACTION,
        KEY_LETTER,
        flipped=False,
    )

    NSGraphicsContext.restoreGraphicsState()
    return rep


def write_png(rep, output_path):
    """Save the rep as PNG; parent dirs are created as needed."""
    from AppKit import NSBitmapImageFileTypePNG

    data = rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {})
    parent = os.path.dirname(output_path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(output_path, "wb") as handle:
        handle.write(bytes(data))
    return output_path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output",
        default="bolo-icon-1024.png",
        help="output PNG path (default: %(default)s)",
    )
    parser.add_argument("--size", type=int, default=SIZE, help="canvas size")
    args = parser.parse_args(argv)
    try:
        rep = render(args.size)
    except ImportError as error:
        print(
            "[make-icon] AppKit is unavailable: {0}. Use a python with pyobjc.".format(error),
            file=sys.stderr,
        )
        return 1
    write_png(rep, args.output)
    print("[make-icon] wrote {0}".format(args.output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
