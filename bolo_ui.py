"""Native controls shared by the Bolo window, setup and the pill.

Everything pressable is drawn as a key: a face with a lip under it that
goes down when pressed. Real NSButton, NSPopUpButton, NSTextField and
NSTextView objects sit underneath, so keyboard focus, VoiceOver and text
editing behave like the rest of macOS. Colors come from bolo_brand.theme.
Import this module only when a window is being built: it needs AppKit.
"""

import AppKit
import objc
from AppKit import (
    NSAttributedString,
    NSBezierPath,
    NSButton,
    NSColor,
    NSFont,
    NSMakeRect,
    NSMutableParagraphStyle,
    NSObject,
    NSPopUpButton,
    NSScrollView,
    NSTextField,
    NSTextView,
    NSView,
)
from Foundation import NSMakeSize

import bolo_brand

WIDTH_SIZABLE = AppKit.NSViewWidthSizable
HEIGHT_SIZABLE = AppKit.NSViewHeightSizable
PIN_RIGHT = AppKit.NSViewMinXMargin
# In a flipped view the minimum y edge is the top, so a flexible top margin
# keeps a control against the bottom.
PIN_BOTTOM = AppKit.NSViewMinYMargin

REGULAR, MEDIUM, SEMIBOLD = 0.0, 0.23, 0.3

color = bolo_brand.native_color


def system_font(size, weight=REGULAR):
    return NSFont.systemFontOfSize_weight_(size, weight)


def styled(text, font, rgb, tracking=0.0, line_height=None, align=0, underline=False,
           truncate=False):
    """One attributed string. `tracking` is in em, `line_height` in points."""
    paragraph = NSMutableParagraphStyle.alloc().init()
    paragraph.setAlignment_(align)
    if line_height:
        paragraph.setMinimumLineHeight_(line_height)
        paragraph.setMaximumLineHeight_(line_height)
    if truncate:
        paragraph.setLineBreakMode_(AppKit.NSLineBreakByTruncatingTail)
    attributes = {
        AppKit.NSFontAttributeName: font,
        AppKit.NSForegroundColorAttributeName: color(rgb),
        AppKit.NSParagraphStyleAttributeName: paragraph,
    }
    if tracking:
        attributes[AppKit.NSKernAttributeName] = tracking * font.pointSize()
    if underline:
        attributes[AppKit.NSUnderlineStyleAttributeName] = 1
    return NSAttributedString.alloc().initWithString_attributes_(text, attributes)


def text_size(string, width=10000.0):
    rect = string.boundingRectWithSize_options_(
        NSMakeSize(width, 100000.0),
        AppKit.NSStringDrawingUsesLineFragmentOrigin | AppKit.NSStringDrawingUsesFontLeading,
    )
    return float(int(rect.size.width + 0.999)), float(int(rect.size.height + 0.999))


def balanced_width(string, width):
    """The narrowest width that needs no more lines than `width` does, so a
    heading breaks into even lines and leaves no single word behind."""
    height = text_size(string, width)[1]
    low, high = width / 3.0, width
    while high - low > 2:
        middle = (low + high) / 2.0
        if text_size(string, middle)[1] > height:
            low = middle
        else:
            high = middle
    return high + 2


def rounded(x, y, w, h, radius):
    radius = min(radius, w / 2.0, h / 2.0)
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        NSMakeRect(x, y, w, h), radius, radius)


def symbol(name, size, rgb, weight=MEDIUM):
    """An SF Symbol in one flat color."""
    image = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, None)
    if image is None:
        return None
    configuration = AppKit.NSImageSymbolConfiguration.configurationWithPointSize_weight_(
        size, weight)
    image = image.imageWithSymbolConfiguration_(configuration)
    tinted = image.copy()
    tinted.setTemplate_(False)
    tinted.lockFocus()
    color(rgb).set()
    AppKit.NSRectFillUsingOperation(
        NSMakeRect(0, 0, *tinted.size()), AppKit.NSCompositingOperationSourceAtop)
    tinted.unlockFocus()
    return tinted


def draw_image(image, x, y):
    """Draw an image upright in a flipped view with its top left at x, y."""
    if image is None:
        return
    size = image.size()
    image.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        NSMakeRect(x, y, size.width, size.height), AppKit.NSZeroRect,
        AppKit.NSCompositingOperationSourceOver, 1.0, True, None)


class BoloTarget(NSObject):
    """Forwards one control action to a Python function."""

    def fire_(self, sender):
        self.call(sender)


def on(control, call):
    target = BoloTarget.alloc().init()
    target.call = call
    control.setTarget_(target)
    control.setAction_("fire:")
    control.bolo_target = target  # a control does not retain its target
    return control


class BoloView(NSView):
    """A flipped view with an optional fill, corner radius and lip."""

    face = None
    lip = None
    edge = None
    radius = 0.0
    depth = 0.0
    on_appearance = None
    on_resize = None

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        if self.face is None:
            return
        size = self.bounds().size
        height = size.height - self.depth
        if self.lip is not None:
            color(self.lip).setFill()
            rounded(0, self.depth, size.width, height, self.radius).fill()
        color(self.face).setFill()
        rounded(0, 0, size.width, height, self.radius).fill()
        if self.edge is not None:
            color(self.edge).setStroke()
            path = rounded(0.5, 0.5, size.width - 1, height - 1, self.radius - 0.5)
            path.stroke()

    def viewDidChangeEffectiveAppearance(self):
        if self.on_appearance is not None:
            self.on_appearance()

    def setFrameSize_(self, size):
        AppKit.NSView.setFrameSize_(self, size)
        if self.on_resize is not None:
            self.on_resize()


class BoloMark(NSView):
    colors = bolo_brand.LIGHT
    letter_only = False  # the menu bar shows the letter without its key

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        size = self.bounds().size.width
        if self.letter_only:
            bolo_brand.draw_letter(0, 0, size, self.colors["ink"], True)
        else:
            bolo_brand.draw_mark(0, 0, size, self.colors)


class BoloButton(NSButton):
    """One drawn button; `look` holds everything drawRect_ needs."""

    look = None

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def drawRect_(self, rect):
        look = self.look
        if look is None:
            return
        size = self.bounds().size
        depth = look["depth"]
        height = size.height - depth
        # A pressed key travels down and leaves a sliver of its lip.
        down = max(0.0, depth - 1.0) if self.isHighlighted() else 0.0
        fade = 1.0 if self.isEnabled() else 0.45
        if look["face"] is not None:
            color(look["lip"] or look["face"], fade).setFill()
            rounded(0, depth, size.width, height, look["radius"]).fill()
            color(look["face"], fade).setFill()
            rounded(0, down, size.width, height, look["radius"]).fill()
            if look["edge"] is not None:
                color(look["edge"], fade).setStroke()
                rounded(0.5, down + 0.5, size.width - 1, height - 1,
                        look["radius"] - 0.5).stroke()
        draw = look.get("draw")
        if draw is not None:
            draw(self, size.width, height, down)
            return
        title = styled(str(self.title()), look["font"], look["ink"],
                       underline=look["underline"], truncate=True)
        if fade < 1.0:
            title = title.mutableCopy()
            title.addAttribute_value_range_(
                AppKit.NSForegroundColorAttributeName, color(look["ink"], fade),
                (0, title.length()))
        icon = look["icon"]
        icon_width = icon.size().width + look["gap"] if icon is not None else 0.0
        width, line = text_size(title)
        if look["align"] == "left":
            x = look["pad"]
        else:
            x = (size.width - width - icon_width) / 2.0
        if icon is not None:
            slot = look["icon_slot"]
            left = x + (slot - icon.size().width) / 2.0 if slot else x
            draw_image(icon, left, down + (height - icon.size().height) / 2.0)
            x += (slot + look["gap"]) if slot else icon_width
        title.drawInRect_(NSMakeRect(
            x, down + (height - line) / 2.0 + look["nudge"], size.width - x, line + 2))

    def keyDown_(self, event):
        step = {125: 1, 126: -1}.get(int(event.keyCode()))
        if step and (self.look or {}).get("move"):
            self.look["move"](step)
        else:
            AppKit.NSButton.keyDown_(self, event)

    def focusRingMaskBounds(self):
        return self.bounds()

    def drawFocusRingMask(self):
        size = self.bounds().size
        radius = (self.look or {}).get("radius") or 6.0
        rounded(0, 0, size.width, size.height, radius).fill()


def make_look(**changes):
    look = {"face": None, "lip": None, "edge": None, "depth": 0.0, "radius": 9.0,
            "ink": (0, 0, 0), "font": system_font(13.5, SEMIBOLD), "underline": False,
            "icon": None, "icon_slot": 0.0, "gap": 7.0, "align": "center", "pad": 0.0,
            "nudge": 0.0, "draw": None, "move": None}
    look.update(changes)
    return look


def button(parent, title, look, frame, call, pin=0, label=None):
    view = BoloButton.alloc().initWithFrame_(NSMakeRect(*frame))
    view.setBordered_(False)
    view.setTitle_(title)
    view.setFocusRingType_(AppKit.NSFocusRingTypeExterior)
    view.look = look
    view.setAutoresizingMask_(pin)
    if label:
        view.setAccessibilityLabel_(label)
    on(view, call)
    parent.addSubview_(view)
    return view


def key_look(colors, kind="button", **changes):
    """The solid ("button") or quiet ("quiet") key button."""
    ink = colors["button_ink"] if kind == "button" else colors["ink"]
    values = {"face": colors[kind], "lip": colors[kind + "_lip"], "ink": ink, "depth": 3.0}
    values.update(changes)
    return make_look(**values)


def key_button(parent, title, colors, x, y, call, kind="button", height=34.0, width=None,
               pin=0, **changes):
    look = key_look(colors, kind, **changes)
    if width is None:
        width = text_size(styled(title, look["font"], look["ink"]))[0] + 32.0
    return button(parent, title, look, (x, y, width, height + look["depth"]), call, pin)


def link_look(colors, rgb=None, underline=True):
    return make_look(ink=rgb or colors["soft"], font=system_font(13.5, MEDIUM),
                     underline=underline, align="left", radius=5.0)


def link(parent, title, colors, x, y, call, rgb=None, underline=True, pin=0, right=None):
    """A text button. With `right` the text ends at that x instead."""
    look = link_look(colors, rgb, underline)
    width = text_size(styled(title, look["font"], look["ink"]))[0] + 2.0
    if right is not None:
        x = right - width
    return button(parent, title, look, (x, y, width, 34.0), call, pin)


class BoloLabel(NSTextField):
    bolo_height = 0.0


def label(parent, string, x, y, width, wrap=True, pin=0, selectable=False):
    """Place an attributed string and return its view; height is measured."""
    height = text_size(string, width)[1] if wrap else text_size(string)[1]
    view = BoloLabel.alloc().initWithFrame_(NSMakeRect(x - 2.0, y, width + 4.0, height + 1.0))
    view.setBezeled_(False)
    view.setBordered_(False)
    view.setDrawsBackground_(False)
    view.setEditable_(False)
    view.setSelectable_(selectable)
    cell = view.cell()
    cell.setWraps_(wrap)
    if not wrap:
        cell.setUsesSingleLineMode_(True)
        cell.setLineBreakMode_(AppKit.NSLineBreakByTruncatingTail)
    view.setAttributedStringValue_(string)
    view.setAutoresizingMask_(pin)
    parent.addSubview_(view)
    view.bolo_height = height
    return view


def box(parent, frame, face=None, radius=0.0, lip=None, depth=0.0, edge=None, pin=0):
    view = BoloView.alloc().initWithFrame_(NSMakeRect(*frame))
    view.face, view.radius, view.lip = face, radius, lip
    view.depth, view.edge = depth, edge
    view.setAutoresizingMask_(pin)
    parent.addSubview_(view)
    return view


def rule(parent, colors, x, y, width):
    return box(parent, (x, y, width, 1), colors["rule"], pin=WIDTH_SIZABLE)


class BoloFieldBox(BoloView):
    """The drawn edge around a text field or editor; heavier while typing."""

    typing = False
    colors = bolo_brand.LIGHT

    def drawRect_(self, rect):
        size = self.bounds().size
        color(self.colors["field"]).setFill()
        rounded(0, 0, size.width, size.height, self.radius).fill()
        line = 2.0 if self.typing else 1.0
        color(self.colors["ink" if self.typing else "edge"]).setStroke()
        path = rounded(line / 2, line / 2, size.width - line, size.height - line,
                       self.radius - line / 2)
        path.setLineWidth_(line)
        path.stroke()

    def mouseDown_(self, event):
        if getattr(self, "input", None) is not None:
            self.window().makeFirstResponder_(self.input)


def _typing(view, state):
    holder = getattr(view, "bolo_box", None)
    if holder is not None:
        holder.typing = state
        holder.setNeedsDisplay_(True)


class BoloField(NSTextField):
    def becomeFirstResponder(self):
        accepted = AppKit.NSTextField.becomeFirstResponder(self)
        if accepted:
            _typing(self, True)
        return accepted

    def textDidChange_(self, note):
        AppKit.NSTextField.textDidChange_(self, note)
        call = getattr(self, "on_change", None)
        if call is not None:
            call(str(self.stringValue()))

    def textDidEndEditing_(self, note):
        _typing(self, False)
        AppKit.NSTextField.textDidEndEditing_(self, note)


class BoloSecureField(AppKit.NSSecureTextField):
    def becomeFirstResponder(self):
        accepted = AppKit.NSSecureTextField.becomeFirstResponder(self)
        if accepted:
            _typing(self, True)
        return accepted

    def textDidChange_(self, note):
        AppKit.NSSecureTextField.textDidChange_(self, note)
        call = getattr(self, "on_change", None)
        if call is not None:
            call(str(self.stringValue()))

    def textDidEndEditing_(self, note):
        _typing(self, False)
        AppKit.NSSecureTextField.textDidEndEditing_(self, note)


def field(parent, colors, frame, placeholder, name, icon=None, on_change=None,
          on_enter=None, secure=False, pin=0, size=14.5):
    """A one-line text field. Returns the editable NSTextField."""
    holder = BoloFieldBox.alloc().initWithFrame_(NSMakeRect(*frame))
    holder.colors, holder.radius = colors, 10.0
    holder.setAutoresizingMask_(pin)
    parent.addSubview_(holder)
    left = 12.0
    if icon:
        image = symbol(icon, 13.0, colors["soft"])
        view = AppKit.NSImageView.alloc().initWithFrame_(
            NSMakeRect(11, (frame[3] - 18) / 2.0, 18, 18))
        view.setImage_(image)
        view.setAccessibilityElement_(False)
        holder.addSubview_(view)
        left = 37.0
    font = system_font(size)
    line = float(int(font.ascender() - font.descender() + font.leading() + 1.5))
    view = (BoloSecureField if secure else BoloField).alloc().initWithFrame_(
        NSMakeRect(left - 2, (frame[3] - line) / 2.0, frame[2] - left - 9, line))
    view.setAutoresizingMask_(WIDTH_SIZABLE)
    view.setBezeled_(False)
    view.setBordered_(False)
    view.setDrawsBackground_(False)
    view.setFocusRingType_(AppKit.NSFocusRingTypeNone)
    view.setFont_(font)
    view.setTextColor_(color(colors["ink"]))
    view.setPlaceholderAttributedString_(styled(placeholder, font, colors["soft"]))
    view.setAccessibilityLabel_(name)
    view.cell().setUsesSingleLineMode_(True)
    view.cell().setScrollable_(True)
    view.cell().setSendsActionOnEndEditing_(False)
    view.bolo_box = holder
    view.on_change = on_change
    holder.input = view
    if on_enter is not None:
        on(view, on_enter)
    holder.addSubview_(view)
    return view


class BoloScroll(NSScrollView):
    """Keeps the overlay scroller. macOS switches every scroll view to the
    wide one when a mouse is connected, and that one covers the rows."""

    def setScrollerStyle_(self, style):
        objc.super(BoloScroll, self).setScrollerStyle_(AppKit.NSScrollerStyleOverlay)


class BoloEditor(NSTextView):
    on_change = None

    def becomeFirstResponder(self):
        accepted = AppKit.NSTextView.becomeFirstResponder(self)
        if accepted:
            _typing(self, True)
        return accepted

    def resignFirstResponder(self):
        accepted = AppKit.NSTextView.resignFirstResponder(self)
        if accepted:
            _typing(self, False)
        return accepted

    def didChangeText(self):
        AppKit.NSTextView.didChangeText(self)
        if self.on_change is not None:
            self.on_change(str(self.string()))


def text_area(parent, frame, inset=(0.0, 0.0), pin=0):
    """A scrolling NSTextView with no background. Returns (scroll, view)."""
    scroll = BoloScroll.alloc().initWithFrame_(NSMakeRect(*frame))
    scroll.setDrawsBackground_(False)
    scroll.setBorderType_(AppKit.NSNoBorder)
    scroll.setHasVerticalScroller_(True)
    scroll.setAutohidesScrollers_(True)
    scroll.setScrollerStyle_(AppKit.NSScrollerStyleOverlay)
    scroll.setAutoresizingMask_(pin)
    size = scroll.contentSize()
    view = BoloEditor.alloc().initWithFrame_(NSMakeRect(0, 0, size.width, size.height))
    view.setMinSize_(NSMakeSize(0, size.height))
    view.setMaxSize_(NSMakeSize(1e7, 1e7))
    view.setVerticallyResizable_(True)
    view.setHorizontallyResizable_(False)
    view.setAutoresizingMask_(WIDTH_SIZABLE)
    view.setDrawsBackground_(False)
    view.setTextContainerInset_(NSMakeSize(*inset))
    view.textContainer().setLineFragmentPadding_(0.0)
    view.textContainer().setWidthTracksTextView_(True)
    view.setFocusRingType_(AppKit.NSFocusRingTypeNone)
    scroll.setDocumentView_(view)
    parent.addSubview_(scroll)
    return scroll, view


def editor(parent, colors, frame, name, font=None, radius=12.0, inset=(16.0, 12.0),
           line_height=None, on_change=None, pin=0):
    """A bordered plain-text editor. Returns its NSTextView."""
    holder = BoloFieldBox.alloc().initWithFrame_(NSMakeRect(*frame))
    holder.colors, holder.radius = colors, radius
    holder.setAutoresizingMask_(pin)
    parent.addSubview_(holder)
    _, view = text_area(holder, (2, 2, frame[2] - 4, frame[3] - 4), inset,
                        WIDTH_SIZABLE | HEIGHT_SIZABLE)
    font = font or system_font(14.5)
    if line_height:
        paragraph = NSMutableParagraphStyle.alloc().init()
        paragraph.setMinimumLineHeight_(line_height)
        paragraph.setMaximumLineHeight_(line_height)
        view.setDefaultParagraphStyle_(paragraph)
        view.setTypingAttributes_({
            AppKit.NSFontAttributeName: font,
            AppKit.NSForegroundColorAttributeName: color(colors["ink"]),
            AppKit.NSParagraphStyleAttributeName: paragraph})
    view.setFont_(font)
    view.setTextColor_(color(colors["ink"]))
    view.setInsertionPointColor_(color(colors["ink"]))
    view.setRichText_(False)
    view.setUsesFontPanel_(False)
    view.setAllowsUndo_(True)
    for off in ("setAutomaticQuoteSubstitutionEnabled_", "setAutomaticDashSubstitutionEnabled_",
                "setAutomaticTextReplacementEnabled_", "setAutomaticSpellingCorrectionEnabled_",
                "setContinuousSpellCheckingEnabled_"):
        getattr(view, off)(False)
    view.setAccessibilityLabel_(name)
    view.bolo_box = holder
    view.on_change = on_change
    holder.input = view
    return view


class BoloSelect(NSPopUpButton):
    colors = bolo_brand.LIGHT

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        colors = self.colors
        size = self.bounds().size
        height = size.height - 2.0
        fade = 1.0 if self.isEnabled() else 0.45
        color(colors["quiet_lip"], fade).setFill()
        rounded(0, 2, size.width, height, 9).fill()
        color(colors["quiet"], fade).setFill()
        rounded(0, 0, size.width, height, 9).fill()
        color(colors["rule"], fade).setStroke()
        rounded(0.5, 0.5, size.width - 1, height - 1, 8.5).stroke()
        title = styled(str(self.titleOfSelectedItem() or ""), system_font(13.5, MEDIUM),
                       colors["ink"], truncate=True)
        line = text_size(title)[1]
        title.drawInRect_(NSMakeRect(13, (height - line) / 2.0, size.width - 47, line + 2))
        chevron = symbol("chevron.down", 11.0, colors["ink"], SEMIBOLD)
        if chevron is not None:
            draw_image(chevron, size.width - 13 - chevron.size().width,
                       (height - chevron.size().height) / 2.0)

    def focusRingMaskBounds(self):
        return self.bounds()

    def drawFocusRingMask(self):
        size = self.bounds().size
        rounded(0, 0, size.width, size.height, 9).fill()


def select(parent, colors, frame, name, options, current, call, pin=0):
    """A drawn popup. `options` are (value, title); `call` gets the value."""
    view = BoloSelect.alloc().initWithFrame_pullsDown_(NSMakeRect(*frame), False)
    view.colors = colors
    view.setBordered_(False)
    # Two devices can share a name, and addItemWithTitle_ would drop one.
    for _, title in options:
        view.menu().addItem_(AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            title, None, ""))
    values = [value for value, _ in options]
    view.values = values
    view.selectItemAtIndex_(values.index(current) if current in values else 0)
    view.setAccessibilityLabel_(name)
    view.setAutoresizingMask_(pin)

    def changed(sender):
        index = sender.indexOfSelectedItem()
        if 0 <= index < len(values):
            call(values[index])

    on(view, changed)
    parent.addSubview_(view)
    return view


KEY_NAMES = {
    "left_option": ("option", "option"),
    "right_option": ("option", "option"),
    "right_control": ("control", "control"),
    "right_shift": ("shift", "shift"),
    "fn": ("fn", "globe"),
    "caps_lock": ("caps lock", "capslock"),
}


class BoloKeycap(NSView):
    """The dictation key. It shows the key's state; it is not a control.

    The view is `ROOM` points larger than the key on every side so the live
    ring and its glow are never cut off.
    """

    ROOM = 26.0
    LIP = 6.0
    colors = bolo_brand.LIGHT
    hotkey = "right_option"
    live = False
    scale = 1.0

    def isFlipped(self):
        return True

    def hitTest_(self, point):
        return None

    def setLive_(self, live):
        if bool(live) != self.live:
            self.live = bool(live)
            self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        colors, room = self.colors, self.ROOM
        size = self.bounds().size
        width, height = size.width - 2 * room, size.height - 2 * room - self.LIP
        travel = 5.0 if self.live else 0.0
        if self.live:
            AppKit.NSGraphicsContext.saveGraphicsState()
            glow = AppKit.NSShadow.alloc().init()
            glow.setShadowColor_(color(bolo_brand.LIVE, 0.85))
            glow.setShadowBlurRadius_(20.0)
            glow.set()
            color(bolo_brand.LIVE).setFill()
            rounded(room - 4, room + travel - 4, width + 8, height + 9, 20).fill()
            AppKit.NSGraphicsContext.restoreGraphicsState()
        color(colors["key_lip"]).setFill()
        rounded(room, room + self.LIP, width, height, 16).fill()
        color(colors["key"]).setFill()
        rounded(room, room + travel, width, height, 16).fill()
        name, glyph = KEY_NAMES.get(self.hotkey, (self.hotkey.upper(), None))
        string = styled(name, bolo_brand.display_font(19 * self.scale, 560, 100),
                        colors["key_ink"])
        text_width, line = text_size(string)
        string.drawAtPoint_((room + width - 16 - text_width,
                             room + travel + height - 8 - line))
        image = symbol(glyph, 16 * self.scale, colors["key_ink"], MEDIUM) if glyph else None
        if image is not None:
            draw_image(image, room + width - 16 - image.size().width, room + travel + 13)


def keycap(parent, colors, hotkey, frame, pin=0, scale=1.0, name=None):
    """Place a keycap whose drawn key (without its lip) fills `frame`."""
    room, lip = BoloKeycap.ROOM, BoloKeycap.LIP
    x, y, w, h = frame
    view = BoloKeycap.alloc().initWithFrame_(
        NSMakeRect(x - room, y - room, w + 2 * room, h + lip + 2 * room))
    view.colors, view.hotkey, view.scale = colors, hotkey, scale
    view.setAutoresizingMask_(pin)
    view.setAccessibilityElement_(True)
    view.setAccessibilityRole_(AppKit.NSAccessibilityImageRole)
    view.setAccessibilityLabel_(name or "")
    parent.addSubview_(view)
    return view


def clear(view):
    for child in list(view.subviews()):
        child.removeFromSuperview()


def scroller(parent, frame, pin=0):
    """A vertical scroll view with a flipped document. Returns (scroll, document)."""
    scroll = BoloScroll.alloc().initWithFrame_(NSMakeRect(*frame))
    scroll.setDrawsBackground_(False)
    scroll.setBorderType_(AppKit.NSNoBorder)
    scroll.setHasVerticalScroller_(True)
    scroll.setAutohidesScrollers_(True)
    scroll.setScrollerStyle_(AppKit.NSScrollerStyleOverlay)
    scroll.setAutoresizingMask_(pin)
    document = BoloView.alloc().initWithFrame_(NSMakeRect(0, 0, frame[2], frame[3]))
    document.setAutoresizingMask_(WIDTH_SIZABLE)
    scroll.setDocumentView_(document)
    parent.addSubview_(scroll)
    return scroll, document


def window(title, width, height, colors, resizable=True, dark=None):
    """A window whose content runs under a transparent title bar."""
    style = (AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable
             | AppKit.NSWindowStyleMaskMiniaturizable
             | AppKit.NSWindowStyleMaskFullSizeContentView)
    if resizable:
        style |= AppKit.NSWindowStyleMaskResizable
    view = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, width, height), style, AppKit.NSBackingStoreBuffered, False)
    view.setTitle_(title)
    view.setTitleVisibility_(AppKit.NSWindowTitleHidden)
    view.setTitlebarAppearsTransparent_(True)
    view.setMovableByWindowBackground_(True)
    view.setReleasedWhenClosed_(False)
    view.setBackgroundColor_(color(colors["page"]))
    if dark is not None:
        view.setAppearance_(AppKit.NSAppearance.appearanceNamed_(
            AppKit.NSAppearanceNameDarkAqua if dark else AppKit.NSAppearanceNameAqua))
    content = BoloView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
    content.face = colors["page"]
    view.setContentView_(content)
    view.center()
    return view, content


def edit_menu(app):
    """The standard Edit shortcuts; without a menu Cmd+V never reaches a field."""
    menu = AppKit.NSMenu.alloc().init()

    def submenu(title, items):
        holder = AppKit.NSMenuItem.alloc().init()
        inner = AppKit.NSMenu.alloc().initWithTitle_(title)
        for name, action, key in items:
            inner.addItemWithTitle_action_keyEquivalent_(name, action, key)
        holder.setSubmenu_(inner)
        menu.addItem_(holder)

    submenu("Bolo", (("Hide Bolo", "hide:", "h"),))
    submenu("Edit", (("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), ("Cut", "cut:", "x"),
                     ("Copy", "copy:", "c"), ("Paste", "paste:", "v"),
                     ("Select All", "selectAll:", "a")))
    submenu("Window", (("Close", "performClose:", "w"), ("Minimize", "performMiniaturize:", "m")))
    app.setMainMenu_(menu)


def png(view, path):
    """Write an offscreen render of a view, for previews and visual checks."""
    bounds = view.bounds()
    image = view.bitmapImageRepForCachingDisplayInRect_(bounds)
    view.cacheDisplayInRect_toBitmapImageRep_(bounds, image)
    data = image.representationUsingType_properties_(AppKit.NSBitmapImageFileTypePNG, {})
    if not data.writeToFile_atomically_(path, True):
        raise OSError("could not write " + path)

