"""The NEON window: tkinter widgets that show an :class:`~neon.gui.assistant.Assistant`.

The window draws the orb, the status line, the chat and the message box, and
passes typing, clicks and keys to the assistant. When a skill asks a yes/no
question ("Close Notepad?"), Yes and No buttons appear above the message box.
About 30 times a second it collects what the background threads have reported
(:meth:`Assistant.process_events`) and moves the orb on by one frame. It does
no slow work itself, so it never freezes.
"""

from __future__ import annotations

import logging
import math
import sys
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from types import TracebackType
from typing import Callable

from neon.gui import theme, wording
from neon.gui.assistant import (
    ERROR,
    MIC_BUSY,
    MIC_LISTENING,
    MIC_LOADING,
    MIC_OFF,
    MIC_READY,
    NEON,
    SKILL,
    USER,
    Assistant,
    ChatMessage,
    Question,
    with_details,
)
from neon.gui.orb import (
    IDLE_PERIOD,
    STATE_COLORS,
    Orb,
    OrbFrame,
    from_hex,
    look,
    loudness,
    meter_position,
    mix,
    render,
    to_hex,
)
from neon.gui.states import IDLE, LISTENING

log = logging.getLogger(__name__)

FRAME_MS = 33  # about 30 frames a second while the orb is busy
IDLE_FRAME_MS = 50  # 20 frames a second are plenty for the slow idle breathing
TOOLTIP_DELAY_MS = 450
TOOLTIP_SHOW_MS = 5000  # how long the mic button explains itself after a press that did nothing
PLACEHOLDER = "Type a message and press Enter"


class NeonWindow:
    """The main window. Create it with a ``tk.Tk`` root, then run ``root.mainloop()``."""

    def __init__(self, root: tk.Tk, assistant: Assistant, *, subtitle: str = "") -> None:
        self.root = root
        self.assistant = assistant
        self.scale = _display_scale(root)
        self.fonts = Fonts(root)
        #: Problems inside the window itself (shown in the chat too); tests check it stays empty.
        self.errors: list[str] = []
        #: Frames drawn so far (the smoke tests use it to see that the window keeps moving).
        self.frames = 0
        self.closed = False
        self._after: str | None = None
        self._shown_epoch = assistant.epoch
        self._shown_count = 0
        self._last_status: tuple[str, str, str] | None = None
        self._focused_on_open = False

        root.title("NEON")
        root.configure(bg=theme.BACKGROUND)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.report_callback_exception = self._report_callback_exception  # type: ignore[method-assign]
        self._place_window()
        self._set_icon()
        self._build(subtitle)
        self._bind_keys()

        self.orb = Orb(now=time.monotonic())
        self.refresh()
        self.prompt.entry.focus_set()
        self._tick()

    def dp(self, value: float) -> int:
        """Pixels for a size given at 100% display scaling."""
        return max(1, round(value * self.scale))

    # -- layout -------------------------------------------------------------------

    def _place_window(self) -> None:
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        width = min(self.dp(theme.WINDOW_WIDTH), screen_width - self.dp(40))
        height = min(self.dp(theme.WINDOW_HEIGHT), screen_height - self.dp(90))
        self.root.minsize(min(width, self.dp(theme.MIN_WIDTH)), min(height, self.dp(theme.MIN_HEIGHT)))
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2 - self.dp(20))
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _set_icon(self) -> None:
        try:
            self._icon = orb_icon(self.root, 64)
            self.root.iconphoto(True, self._icon)
        except tk.TclError:  # pragma: no cover - cosmetic only
            log.debug("Could not set the window icon", exc_info=True)

    def _build(self, subtitle: str) -> None:
        margin = self.dp(theme.SIDE_MARGIN)
        root = self.root

        header = tk.Frame(root, bg=theme.BACKGROUND)
        header.pack(side="top", fill="x", padx=margin, pady=(self.dp(14), 0))
        self.title = letter_spaced(header, "NEON", self.fonts.title, theme.ACCENT, self.dp(4))
        self.title.pack(side="left")
        self.subtitle_label = tk.Label(
            header, text=subtitle, font=self.fonts.small, fg=theme.TEXT_FAINT, bg=theme.BACKGROUND
        )
        self.subtitle_label.pack(side="right")

        self.orb_view = OrbView(root, self.dp(theme.ORB_HEIGHT))
        self.orb_view.canvas.pack(side="top", fill="x")

        # Room for two lines and the level meter, so a longer message never makes the layout jump.
        status_box = tk.Frame(
            root,
            bg=theme.BACKGROUND,
            height=2 * self.fonts.status.metrics("linespace") + self.dp(4) + self.dp(LevelMeter.HEIGHT),
        )
        status_box.pack(side="top", fill="x", padx=margin, pady=(0, self.dp(10)))
        status_box.pack_propagate(False)
        self.meter = LevelMeter(status_box, self)
        self.meter.canvas.pack(side="bottom")
        self.status_label = tk.Label(
            status_box,
            font=self.fonts.status,
            fg=theme.TEXT_DIM,
            bg=theme.BACKGROUND,
            justify="center",
            wraplength=self.dp(theme.WINDOW_WIDTH - 2 * theme.SIDE_MARGIN),
        )
        self.status_label.pack(fill="both", expand=True)
        divider = tk.Frame(root, bg=theme.BORDER, height=1)
        divider.pack(side="top", fill="x", padx=margin)

        # The message box goes in before the chat, so a small window squeezes the chat, not it.
        composer = tk.Frame(root, bg=theme.BACKGROUND)
        composer.pack(side="bottom", fill="x", padx=margin, pady=(self.dp(10), self.dp(16)))
        composer.columnconfigure(0, weight=1)
        self.prompt = PromptBox(composer, self)
        self.prompt.canvas.grid(row=0, column=0, sticky="ew")
        self.mic = MicButton(composer, self, self._toggle_mic)
        self.mic.canvas.grid(row=0, column=1, padx=(self.dp(10), 0))

        self.chat = ChatView(root, self)
        self.chat.frame.pack(side="top", fill="both", expand=True)
        # Shown above the message box while a skill waits for a yes or no.
        self.question_bar = QuestionBar(root, self)
        root.bind("<Configure>", self._resized, add="+")

    def _bind_keys(self) -> None:
        entry = self.prompt.entry
        entry.bind("<Return>", self._send)
        entry.bind("<KP_Enter>", self._send)
        # On the message box itself, stop Tk's own Ctrl+Space binding (start a selection).
        entry.bind("<Control-space>", lambda event: (self._toggle_mic(), "break")[1])
        self.root.bind("<Control-space>", lambda event: self._toggle_mic())
        # F2 as well: some Windows keyboards use Ctrl+Space to switch the input language.
        self.root.bind("<F2>", lambda event: self._toggle_mic())
        # Escape answers a question with No.
        self.root.bind("<Escape>", lambda event: self.answer(False))
        # Typing goes to the message box from the moment the window appears.
        self.root.bind("<Map>", self._take_focus_on_open, add="+")
        self.root.bind_all("<MouseWheel>", self.chat.on_mouse_wheel, add="+")
        self.root.bind_all("<Button-4>", self.chat.on_mouse_wheel, add="+")
        self.root.bind_all("<Button-5>", self.chat.on_mouse_wheel, add="+")

    def _take_focus_on_open(self, event: tk.Event) -> None:
        """Give the message box the keyboard focus the first time the window appears.

        Windows does not always make a new window the active one: it can open behind
        the terminal that started it. Until it is active, Enter and F2 reach nothing
        and typing goes to the terminal, so Neon asks for the focus once, itself.
        """
        if event.widget is not self.root or self._focused_on_open:
            return  # the <Map> of a widget inside the window, or not the first time
        self._focused_on_open = True
        self.prompt.entry.focus_force()

    def _resized(self, event: tk.Event) -> None:
        if event.widget is self.root:
            self.status_label.configure(wraplength=max(self.dp(120), event.width - 2 * self.dp(theme.SIDE_MARGIN)))
            self.question_bar.label.configure(
                wraplength=max(self.dp(120), event.width - 2 * self.dp(theme.SIDE_MARGIN) - self.dp(150))
            )

    # -- actions ------------------------------------------------------------------

    def _send(self, event: tk.Event | None = None) -> str:
        text = self.prompt.text()
        if self.assistant.send_text(text):
            self.prompt.clear()
        self.refresh()
        return "break"

    def _toggle_mic(self) -> None:
        """The mic button, F2 or Ctrl+Space: start or stop listening, or say why not."""
        if self.closed:
            return
        if not self.assistant.toggle_listening():
            self.mic.tooltip.show_for(TOOLTIP_SHOW_MS)  # why not, right next to the button
        self.refresh()

    def answer(self, yes: bool) -> None:
        """The Yes or No button of a question."""
        if self.closed:
            return
        self.assistant.answer(yes)
        self.refresh()

    def close(self) -> None:
        """Close the window (also what the window's X button does)."""
        if self.closed:
            return
        self.closed = True
        if self._after is not None:
            try:
                self.root.after_cancel(self._after)
            except tk.TclError:
                pass
        self.mic.tooltip.hide()
        self.assistant.shutdown()
        try:
            self.root.destroy()
        except tk.TclError:  # pragma: no cover - already gone
            pass

    # -- updating -------------------------------------------------------------------

    def refresh(self) -> None:
        """Bring the status line, the chat and the mic button up to date."""
        assistant = self.assistant
        self.refresh_status()
        if assistant.epoch != self._shown_epoch:
            self._shown_epoch = assistant.epoch
            self._shown_count = 0
            self.chat.clear()
        for message in assistant.messages[self._shown_count :]:
            self.chat.add(message)
        self._shown_count = len(assistant.messages)
        self.question_bar.show(assistant.question)
        self.mic.show(assistant.mic_mode)
        self.mic.tooltip.update_text()
        subtitle = assistant.agent.provider.describe()  # changes if Neon falls back to another model
        if self.subtitle_label.cget("text") != subtitle:
            self.subtitle_label.configure(text=subtitle)

    def refresh_status(self) -> None:
        assistant = self.assistant
        status = (assistant.status, assistant.status_tone, assistant.state)
        if status != self._last_status:
            self._last_status = status
            self.status_label.configure(text=status[0], fg=theme.status_color(status[2], status[1]))

    def _tick(self) -> None:
        if self.closed:
            return
        assistant = self.assistant
        try:
            if assistant.process_events():
                self.refresh()
            else:
                self.refresh_status()  # it can change by itself (download progress, short notes)
            if assistant.close_requested:
                self.close()
                return
            now = time.monotonic()
            self.orb.set_state(assistant.state, now)
            listening = assistant.state == LISTENING
            self.orb.feed_level(loudness(assistant.mic_level, assistant.speech_threshold) if listening else 0.0)
            if self.root.winfo_viewable():
                self.orb_view.draw(self.orb.frame(now))
                self.mic.animate(now, self.orb.level)
                self.meter.show(listening, assistant.mic_level, assistant.speech_threshold)
            self.frames += 1
        except Exception as exc:  # noqa: BLE001 - one bad frame must not stop the window
            self._window_error(exc)
        calm = assistant.state == IDLE and self.orb.transition(time.monotonic()) >= 1.0
        self._after = self.root.after(IDLE_FRAME_MS if calm else FRAME_MS, self._tick)

    def _report_callback_exception(
        self, kind: type[BaseException], exc: BaseException, traceback: TracebackType | None
    ) -> None:
        """Tk calls this for an error in any click or key handler: show it, never a traceback."""
        if issubclass(kind, KeyboardInterrupt):  # Ctrl+C in the terminal that started Neon
            self.close()
            return
        self._window_error(exc)

    def _window_error(self, exc: BaseException) -> None:
        self.errors.append(f"{type(exc).__name__}: {exc}")
        if len(self.errors) > 20:  # something keeps failing: do not flood the chat
            return
        log.error("Window error", exc_info=exc)
        try:
            self.assistant.report_error(with_details(f"Sorry, something went wrong in the window: {exc}"))
            self.refresh()
        except Exception:  # noqa: BLE001
            log.debug("Could not show a window error", exc_info=True)


class Fonts:
    """The window's fonts, using the nicest family installed."""

    def __init__(self, root: tk.Misc) -> None:
        self.family = pick_font_family(root)
        self.body = tkfont.Font(root, family=self.family, size=theme.BODY_SIZE)
        self.small = tkfont.Font(root, family=self.family, size=theme.SMALL_SIZE)
        self.status = tkfont.Font(root, family=self.family, size=theme.STATUS_SIZE)
        self.title = tkfont.Font(root, family=self.family, size=theme.TITLE_SIZE, weight="bold")


def pick_font_family(root: tk.Misc) -> str:
    try:
        installed = {name.lower(): name for name in tkfont.families(root)}
    except tk.TclError:  # pragma: no cover
        installed = {}
    for family in theme.FONT_FAMILIES:
        if family.lower() in installed:
            return installed[family.lower()]
    return tkfont.nametofont("TkDefaultFont", root).actual("family")


class OrbView:
    """Draws :class:`OrbFrame` s on a canvas, reusing the same shapes every frame."""

    GLOW_STEPS = 28
    CORE_STEPS = 22
    MAX_RINGS = 6
    MAX_ARCS = 6

    def __init__(self, parent: tk.Misc, height: int) -> None:
        self.canvas = tk.Canvas(parent, height=height, bg=theme.BACKGROUND, highlightthickness=0, bd=0)
        self.background = from_hex(theme.BACKGROUND)
        canvas = self.canvas
        self.discs = [
            canvas.create_oval(0, 0, 0, 0, fill=theme.BACKGROUND, outline="", state="hidden")
            for _ in range(self.GLOW_STEPS + self.CORE_STEPS)
        ]
        self.rings = [
            canvas.create_oval(0, 0, 0, 0, outline=theme.BACKGROUND, width=1, state="hidden")
            for _ in range(self.MAX_RINGS)
        ]
        self.arcs = [
            canvas.create_arc(0, 0, 0, 0, style="arc", outline=theme.BACKGROUND, width=1, state="hidden")
            for _ in range(self.MAX_ARCS)
        ]
        self._cache: dict[int, tuple[object, ...]] = {}

    def draw(self, frame: OrbFrame) -> None:
        canvas = self.canvas
        width = canvas.winfo_width()
        height = canvas.winfo_height()
        if width < 4 or height < 4:
            # Not laid out yet (on Windows the first frames can come before that): use the
            # size it asked for, in pixels. cget("width") is Tk's own default, "10c" (10 cm).
            width = max(4, canvas.winfo_reqwidth())
            height = max(4, canvas.winfo_reqheight())
        cx, cy = width / 2, height / 2
        size = max(10.0, min(width, height) / 2 - 4)  # radius 1.0 in pixels
        drawing = render(frame, self.background, glow_steps=self.GLOW_STEPS, core_steps=self.CORE_STEPS)

        for item, disc in zip(self.discs, drawing.discs):
            radius = disc.radius * size
            x = cx + disc.dx * size
            y = cy + disc.dy * size
            self._set(item, (x - radius, y - radius, x + radius, y + radius), fill=disc.color, state="normal")
        for item in self.discs[len(drawing.discs) :]:
            self._set(item, None, state="hidden")

        for item, ring in zip(self.rings, drawing.rings):
            radius = ring.radius * size
            self._set(
                item,
                (cx - radius, cy - radius, cx + radius, cy + radius),
                outline=ring.color,
                width=max(1, round(ring.width * size)),
                state="normal",
            )
        for item in self.rings[len(drawing.rings) :]:
            self._set(item, None, state="hidden")

        for item, arc in zip(self.arcs, drawing.arcs):
            radius = arc.radius * size
            self._set(
                item,
                (cx - radius, cy - radius, cx + radius, cy + radius),
                start=arc.start,
                extent=arc.extent,
                outline=arc.color,
                width=max(1, round(arc.width * size)),
                state="normal",
            )
        for item in self.arcs[len(drawing.arcs) :]:
            self._set(item, None, state="hidden")

    def _set(self, item: int, coords: tuple[float, ...] | None, **options: object) -> None:
        """Change a shape, skipping Tk calls when nothing changed (keeps drawing cheap)."""
        rounded = tuple(round(value, 1) for value in coords) if coords is not None else None
        key = (rounded, tuple(sorted(options.items())))
        if self._cache.get(item) == key:
            return
        self._cache[item] = key
        if rounded is not None:
            self.canvas.coords(item, *rounded)
        self.canvas.itemconfigure(item, **options)


class ChatView:
    """The conversation: chat bubbles on a scrollable canvas."""

    def __init__(self, parent: tk.Misc, window: NeonWindow) -> None:
        self.window = window
        dp = window.dp
        self.fonts = window.fonts
        self.margin = dp(theme.SIDE_MARGIN)
        self.pad_x = dp(14)
        self.pad_y = dp(9)
        self.radius = dp(16)
        self.gap = dp(10)
        self.top = dp(14)

        self.frame = tk.Frame(parent, bg=theme.BACKGROUND)
        self.canvas = tk.Canvas(
            self.frame, bg=theme.BACKGROUND, highlightthickness=0, bd=0, yscrollincrement=dp(20)
        )
        self.canvas.pack(fill="both", expand=True)
        _style_scrollbar(window.root, dp(8))
        self.scrollbar = ttk.Scrollbar(
            self.frame, orient="vertical", command=self.canvas.yview, style="Neon.Vertical.TScrollbar"
        )
        self.scrollbar_shown = False
        self.canvas.configure(yscrollcommand=self._scrolled)
        self.canvas.bind("<Configure>", self._resized)
        self.menu = tk.Menu(
            self.canvas,
            tearoff=False,
            bg=theme.SURFACE_RAISED,
            fg=theme.TEXT,
            activebackground=theme.SELECTION,
            activeforeground=theme.TEXT,
            bd=0,
        )
        self._menu_text = ""
        self.menu.add_command(label="Copy", command=self._copy)
        self.messages: list[ChatMessage] = []
        self._width = 0
        self._bottom = self.top
        self._wheel = 0  # mouse-wheel movement not yet scrolled (touchpads send small amounts)

    def add(self, message: ChatMessage) -> None:
        at_end = self.canvas.yview()[1] >= 0.999
        self.messages.append(message)
        previous = self.messages[-2] if len(self.messages) > 1 else None
        self._draw(len(self.messages) - 1, message, previous)
        self._update_region()
        if at_end or message.role == USER:
            self.canvas.yview_moveto(1.0)

    def clear(self) -> None:
        self.messages = []
        self.canvas.delete("all")
        self._bottom = self.top
        self._update_region()

    def item_texts(self) -> list[str]:
        """The text of every message on screen, in order (for tests)."""
        return [self.canvas.itemcget(item, "text") for item in self.canvas.find_withtag("body")]

    def on_mouse_wheel(self, event: tk.Event) -> None:
        """Scroll the chat: one notch of a mouse wheel moves three lines.

        Windows sends 120 per notch (touchpads send smaller amounts, which add
        up), macOS sends a few units per step, and Linux sends buttons 4 and 5.
        """
        if not self.scrollbar_shown:
            return
        number = getattr(event, "num", None)
        if number in (4, 5):
            steps = -3 if number == 4 else 3
        else:
            delta = int(getattr(event, "delta", 0) or 0)
            if sys.platform == "darwin":
                steps = -delta
            else:
                self._wheel -= delta * 3
                steps = int(self._wheel / 120)
                self._wheel -= steps * 120
        if steps:
            self.canvas.yview_scroll(steps, "units")

    # -- drawing ------------------------------------------------------------------

    def _resized(self, event: tk.Event) -> None:
        if event.width != self._width:
            self._width = event.width
            self._relayout()

    def _relayout(self) -> None:
        at_end = self.canvas.yview()[1] >= 0.999
        self.canvas.delete("all")
        self._bottom = self.top
        previous = None
        for index, message in enumerate(self.messages):
            self._draw(index, message, previous)
            previous = message
        self._update_region()
        if at_end:
            self.canvas.yview_moveto(1.0)

    def _draw(self, index: int, message: ChatMessage, previous: ChatMessage | None) -> None:
        canvas = self.canvas
        width = max(self._width, canvas.winfo_width(), self.window.dp(200))
        tag = f"message{index}"
        if previous is not None:
            same_side = previous.role == message.role or {previous.role, message.role} <= {NEON, SKILL}
            self._bottom += self.gap // 2 if same_side else self.gap
        top = self._bottom

        if message.role in (USER, NEON, ERROR):
            bubble_width = min(int(width * 0.8), self.window.dp(560))
            text_width = max(self.window.dp(80), bubble_width - 2 * self.pad_x)
            colors = {
                USER: (theme.USER_BUBBLE, theme.USER_TEXT, ""),
                NEON: (theme.SURFACE, theme.TEXT, ""),
                ERROR: (theme.ERROR_BUBBLE, theme.ERROR_TEXT, theme.ERROR_BORDER),
            }
            fill, ink, outline = colors[message.role]
            text = canvas.create_text(
                0, 0, text=message.text, font=self.fonts.body, fill=ink, width=text_width, anchor="nw",
                tags=(tag, "body"),
            )
            x1, y1, x2, y2 = canvas.bbox(text)
            inner_width, inner_height = x2 - x1, y2 - y1
            if message.role == USER:
                left = width - self.margin - inner_width - 2 * self.pad_x
            else:
                left = self.margin
            canvas.coords(text, left + self.pad_x, top + self.pad_y)
            bottom = top + inner_height + 2 * self.pad_y
            bubble = rounded_rectangle(
                canvas,
                left,
                top,
                left + inner_width + 2 * self.pad_x,
                bottom,
                self.radius,
                fill=fill,
                outline=outline,
                tags=(tag,),
            )
            canvas.tag_lower(bubble, text)
            self._bottom = bottom
            if message.spoken:
                caption = canvas.create_text(
                    width - self.margin - self.pad_x // 2,
                    bottom + self.window.dp(3),
                    text="spoken",
                    font=self.fonts.small,
                    fill=theme.TEXT_FAINT,
                    anchor="ne",
                    tags=(tag,),
                )
                self._bottom = canvas.bbox(caption)[3]
        elif message.role == SKILL:
            dot = self.window.dp(6)
            middle = top + self.fonts.small.metrics("linespace") / 2
            left = self.margin + self.window.dp(4)
            canvas.create_oval(
                left, middle - dot / 2, left + dot, middle + dot / 2, fill=theme.ACCENT_SOFT, outline="", tags=(tag,)
            )
            text = canvas.create_text(
                left + dot + self.window.dp(7),
                top,
                text=message.text,
                font=self.fonts.small,
                fill=theme.TEXT_FAINT,
                width=max(self.window.dp(80), width - 2 * self.margin - dot - self.window.dp(12)),
                anchor="nw",
                tags=(tag, "body"),
            )
            self._bottom = canvas.bbox(text)[3]
        else:  # INFO: a quiet line in the middle
            text = canvas.create_text(
                width / 2,
                top,
                text=message.text,
                font=self.fonts.small,
                fill=theme.INFO_TEXT,
                width=max(self.window.dp(80), int(width * 0.86)),
                justify="center",
                anchor="n",
                tags=(tag, "body"),
            )
            self._bottom = canvas.bbox(text)[3]

        for button in ("<Button-3>", "<Button-2>"):
            canvas.tag_bind(tag, button, lambda event, text=message.text: self._open_menu(event, text))

    def _update_region(self) -> None:
        height = max(self._bottom + self.top, self.canvas.winfo_height())
        self.canvas.configure(scrollregion=(0, 0, max(1, self._width), height))

    def _scrolled(self, first: str, last: str) -> None:
        self.scrollbar.set(first, last)
        needed = float(first) > 0.0 or float(last) < 1.0
        if needed and not self.scrollbar_shown:
            self.scrollbar.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne", x=-self.window.dp(3))
            self.scrollbar_shown = True
        elif not needed and self.scrollbar_shown:
            self.scrollbar.place_forget()
            self.scrollbar_shown = False

    def _open_menu(self, event: tk.Event, text: str) -> None:
        self._menu_text = text
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.menu.grab_release()

    def _copy(self) -> None:
        root = self.window.root
        root.clipboard_clear()
        root.clipboard_append(self._menu_text)


class PromptBox:
    """The rounded message box, with a hint while it is empty."""

    def __init__(self, parent: tk.Misc, window: NeonWindow) -> None:
        dp = window.dp
        self.height = dp(46)
        self.inset = dp(18)
        self.canvas = tk.Canvas(parent, height=self.height, bg=theme.BACKGROUND, highlightthickness=0, bd=0)
        self.text_var = tk.StringVar(parent)
        self.entry = tk.Entry(
            self.canvas,
            textvariable=self.text_var,
            font=window.fonts.body,
            bd=0,
            relief="flat",
            highlightthickness=0,
            bg=theme.SURFACE_RAISED,
            fg=theme.TEXT,
            insertbackground=theme.TEXT,
            selectbackground=theme.SELECTION,
            selectforeground=theme.TEXT,
        )
        self.placeholder = tk.Label(
            self.canvas, text=PLACEHOLDER, font=window.fonts.body, bg=theme.SURFACE_RAISED, fg=theme.TEXT_FAINT, bd=0
        )
        self.background = rounded_rectangle(
            self.canvas, 1, 1, 100, self.height - 1, self.height // 2, fill=theme.SURFACE_RAISED, outline=theme.BORDER
        )
        middle = self.height // 2
        self.entry_item = self.canvas.create_window(self.inset, middle, window=self.entry, anchor="w")
        self.placeholder_item = self.canvas.create_window(self.inset + dp(2), middle, window=self.placeholder, anchor="w")
        self.canvas.bind("<Configure>", self._resized)
        self.canvas.bind("<Button-1>", lambda event: self.entry.focus_set())
        self.placeholder.bind("<Button-1>", lambda event: self.entry.focus_set())
        self.entry.bind("<FocusIn>", lambda event: self._outline(theme.ACCENT_SOFT), add="+")
        self.entry.bind("<FocusOut>", lambda event: self._outline(theme.BORDER), add="+")
        self.text_var.trace_add("write", lambda *args: self._update_placeholder())

    def text(self) -> str:
        return self.text_var.get()

    def clear(self) -> None:
        self.text_var.set("")

    def _resized(self, event: tk.Event) -> None:
        width = event.width
        self.canvas.delete(self.background)
        self.background = rounded_rectangle(
            self.canvas,
            1,
            1,
            width - 1,
            self.height - 1,
            self.height // 2,
            fill=theme.SURFACE_RAISED,
            outline=theme.ACCENT_SOFT if self.entry.focus_get() is self.entry else theme.BORDER,
        )
        self.canvas.tag_lower(self.background)
        self.canvas.itemconfigure(self.entry_item, width=max(20, width - 2 * self.inset))

    def _outline(self, color: str) -> None:
        self.canvas.itemconfigure(self.background, outline=color)

    def _update_placeholder(self) -> None:
        state = "hidden" if self.text_var.get() else "normal"
        self.canvas.itemconfigure(self.placeholder_item, state=state)


class MicButton:
    """The round push-to-talk button, drawn on a small canvas."""

    def __init__(self, parent: tk.Misc, window: NeonWindow, on_click: Callable[[], None]) -> None:
        dp = window.dp
        self.window = window
        self.size = dp(46)
        self.mode = MIC_LOADING
        self.hover = False
        canvas = self.canvas = tk.Canvas(
            parent, width=self.size, height=self.size, bg=theme.BACKGROUND, highlightthickness=0, bd=0
        )
        s = self.size
        c = s / 2
        self.circle = canvas.create_oval(dp(3), dp(3), s - dp(3), s - dp(3), fill=theme.SURFACE_RAISED, outline=theme.BORDER)
        self.body = canvas.create_line(c, c - dp(8), c, c + dp(1), width=dp(7), capstyle="round")
        self.cup = canvas.create_arc(
            c - dp(8), c - dp(11), c + dp(8), c + dp(5), start=200, extent=140, style="arc", width=dp(2)
        )
        self.stem = canvas.create_line(c, c + dp(5), c, c + dp(10), width=dp(2))
        self.base = canvas.create_line(c - dp(4), c + dp(10), c + dp(4), c + dp(10), width=dp(2), capstyle="round")
        self.slash = canvas.create_line(c - dp(9), c - dp(10), c + dp(9), c + dp(10), width=dp(2), state="hidden")
        self.on_click = on_click
        canvas.bind("<Button-1>", self._clicked)
        canvas.bind("<Enter>", lambda event: self._hover(True), add="+")
        canvas.bind("<Leave>", lambda event: self._hover(False), add="+")
        self.tooltip = Tooltip(canvas, window, lambda: window.assistant.mic_hint)
        self._paint()

    def _clicked(self, event: tk.Event) -> None:
        # Always pass the click on, whatever the button looks like: the window then
        # starts or stops listening, or says why it cannot.
        self.tooltip.hide()
        self.on_click()

    def show(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self._paint()

    def animate(self, now: float, level: float) -> None:
        """While listening, the button glows brighter with your voice."""
        if self.mode != MIC_LISTENING:
            return
        strength = 0.72 + 0.08 * math.sin(now * 4.0) + 0.2 * level
        color = to_hex(mix(from_hex(theme.BACKGROUND), STATE_COLORS[LISTENING], strength))
        self.canvas.itemconfigure(self.circle, fill=color, outline=color)

    def _hover(self, inside: bool) -> None:
        self.hover = inside
        self._paint()

    def _paint(self) -> None:
        canvas = self.canvas
        mode = self.mode
        fill, outline, ink = theme.SURFACE_RAISED, theme.BORDER, theme.TEXT
        if mode == MIC_READY:
            outline = theme.ACCENT if self.hover else theme.BORDER
            ink = theme.ACCENT if self.hover else theme.TEXT
        elif mode == MIC_LISTENING:
            fill, outline, ink = theme.LISTENING_FILL, theme.LISTENING_FILL, theme.BACKGROUND
        elif mode in (MIC_BUSY, MIC_LOADING):
            ink = theme.TEXT_FAINT
        else:  # MIC_OFF
            ink = theme.TEXT_FAINT
            fill = theme.BACKGROUND
        canvas.itemconfigure(self.circle, fill=fill, outline=outline)
        for item in (self.body, self.stem, self.base, self.slash):
            canvas.itemconfigure(item, fill=ink)
        canvas.itemconfigure(self.cup, outline=ink)
        canvas.itemconfigure(self.slash, state="normal" if mode == MIC_OFF else "hidden")
        canvas.configure(cursor="hand2" if mode in (MIC_READY, MIC_LISTENING) else "")


class QuestionBar:
    """A skill's yes/no question ("Close Notepad?") with Yes and No buttons, above the message box."""

    def __init__(self, root: tk.Misc, window: NeonWindow) -> None:
        dp = window.dp
        self.window = window
        self.question: Question | None = None
        self.frame = tk.Frame(root, bg=theme.BACKGROUND)
        self.no = PillButton(self.frame, window, wording.NO, lambda: window.answer(False))
        self.no.canvas.pack(side="right", padx=(dp(8), 0))
        self.yes = PillButton(self.frame, window, wording.YES, lambda: window.answer(True), primary=True)
        self.yes.canvas.pack(side="right")
        self.label = tk.Label(
            self.frame,
            font=window.fonts.body,
            fg=theme.TEXT,
            bg=theme.BACKGROUND,
            justify="left",
            anchor="w",
            wraplength=dp(theme.WINDOW_WIDTH - 2 * theme.SIDE_MARGIN - 150),
        )
        self.label.pack(side="left", fill="x", expand=True)

    @property
    def visible(self) -> bool:
        return self.question is not None

    def show(self, question: Question | None) -> None:
        if question is self.question:
            return
        self.question = question
        if question is None:
            self.frame.pack_forget()
            return
        self.label.configure(text=question.text)
        window = self.window
        margin = window.dp(theme.SIDE_MARGIN)
        # Between the chat and the message box (the chat gives up the room).
        self.frame.pack(side="bottom", fill="x", padx=margin, pady=(window.dp(10), 0), before=window.chat.frame)
        # The chat is now shorter: keep the question, its newest message, in view.
        window.root.update_idletasks()
        window.chat.canvas.yview_moveto(1.0)


class PillButton:
    """A rounded button with a word on it (Yes, No)."""

    def __init__(
        self, parent: tk.Misc, window: NeonWindow, text: str, on_click: Callable[[], None], *, primary: bool = False
    ) -> None:
        dp = window.dp
        font = window.fonts.body
        self.width = font.measure(text) + dp(40)
        self.height = font.metrics("linespace") + dp(16)
        self.fill, self.hover_fill = (theme.YES_FILL, theme.YES_HOVER) if primary else (theme.NO_FILL, theme.NO_HOVER)
        self.on_click = on_click
        canvas = self.canvas = tk.Canvas(
            parent, width=self.width, height=self.height, bg=theme.BACKGROUND, highlightthickness=0, bd=0, cursor="hand2"
        )
        self.shape = rounded_rectangle(
            canvas,
            1,
            1,
            self.width - 1,
            self.height - 1,
            self.height // 2,
            fill=self.fill,
            outline=self.fill if primary else theme.BORDER,
        )
        self.text = canvas.create_text(
            self.width / 2, self.height / 2, text=text, font=font, fill=theme.YES_TEXT if primary else theme.TEXT
        )
        canvas.bind("<Button-1>", lambda event: self.on_click())
        canvas.bind("<Enter>", lambda event: canvas.itemconfigure(self.shape, fill=self.hover_fill), add="+")
        canvas.bind("<Leave>", lambda event: canvas.itemconfigure(self.shape, fill=self.fill), add="+")


class LevelMeter:
    """A thin bar under the status line that shows the microphone level while listening.

    The small mark is the level that counts as speech: when the bar passes it
    (and turns green), Neon can hear you. It is empty the rest of the time.
    """

    WIDTH = 170  # at 100% display scaling
    HEIGHT = 12

    def __init__(self, parent: tk.Misc, window: NeonWindow) -> None:
        dp = window.dp
        self.width = dp(self.WIDTH)
        self.height = dp(self.HEIGHT)
        self.thickness = dp(4)
        self.visible = False
        self._last: tuple[object, ...] | None = None
        canvas = self.canvas = tk.Canvas(
            parent, width=self.width, height=self.height, bg=theme.BACKGROUND, highlightthickness=0, bd=0
        )
        middle = self.height / 2
        left, right = self.thickness, self.width - self.thickness
        self.left, self.right = left, right
        self.track = canvas.create_line(
            left, middle, right, middle, width=self.thickness, capstyle="round", fill=theme.METER_TRACK, state="hidden"
        )
        self.bar = canvas.create_line(
            left, middle, left, middle, width=self.thickness, capstyle="round", fill=theme.METER_QUIET, state="hidden"
        )
        self.mark = canvas.create_line(
            left, 1, left, self.height - 1, width=dp(2), fill=theme.METER_MARK, state="hidden"
        )

    def show(self, listening: bool, level: float, threshold: float) -> None:
        """Draw the current level (skipped when nothing changed, so it costs nothing at rest)."""
        canvas = self.canvas
        if not listening:
            if self.visible:
                self.visible = False
                self._last = None
                for item in (self.track, self.bar, self.mark):
                    canvas.itemconfigure(item, state="hidden")
            return
        span = self.right - self.left
        end = self.left + span * meter_position(level)
        mark = self.left + span * meter_position(threshold)
        color = theme.METER_SPEECH if level >= threshold else theme.METER_QUIET
        key = (round(end), round(mark), color)
        if key == self._last and self.visible:
            return
        self._last = key
        self.visible = True
        middle = self.height / 2
        canvas.coords(self.bar, self.left, middle, end, middle)
        canvas.coords(self.mark, mark, 1, mark, self.height - 1)
        canvas.itemconfigure(self.track, state="normal")
        canvas.itemconfigure(self.bar, fill=color, state="normal" if end > self.left + 0.5 else "hidden")
        canvas.itemconfigure(self.mark, state="normal")


class Tooltip:
    """A small dark label that appears when the pointer rests on a widget."""

    def __init__(self, widget: tk.Widget, window: NeonWindow, text: Callable[[], str]) -> None:
        self.widget = widget
        self.window = window
        self.text = text
        self.popup: tk.Toplevel | None = None
        self.label: tk.Label | None = None
        self._pending: str | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", lambda event: self.hide(), add="+")
        widget.bind("<ButtonPress>", lambda event: self.hide(), add="+")

    @property
    def visible(self) -> bool:
        return self.popup is not None

    def show_for(self, milliseconds: int) -> None:
        """Show the tooltip now, and hide it again after a while."""
        self.show()
        if self.popup is not None:
            self._pending = self.widget.after(milliseconds, self.hide)

    def show(self) -> None:
        self._pending = None
        text = self.text()
        if not text:
            return
        if self.popup is None:
            dp = self.window.dp
            self.popup = tk.Toplevel(self.widget)
            self.popup.wm_overrideredirect(True)
            self.popup.configure(bg=theme.BORDER)
            self.label = tk.Label(
                self.popup,
                text=text,
                font=self.window.fonts.small,
                bg=theme.SURFACE_RAISED,
                fg=theme.TEXT,
                justify="left",
                wraplength=dp(420),
                padx=dp(10),
                pady=dp(7),
            )
            self.label.pack(padx=1, pady=1)
        self._place()

    def update_text(self) -> None:
        if self.label is not None:
            text = self.text()
            if text != self.label.cget("text"):
                self.label.configure(text=text)
                self._place()

    def hide(self) -> None:
        if self._pending is not None:
            try:
                self.widget.after_cancel(self._pending)
            except tk.TclError:
                pass
            self._pending = None
        if self.popup is not None:
            try:
                self.popup.destroy()
            except tk.TclError:
                pass
        self.popup = None
        self.label = None

    def _schedule(self, event: tk.Event | None = None) -> None:
        self.hide()
        self._pending = self.widget.after(TOOLTIP_DELAY_MS, self.show)

    def _place(self) -> None:
        popup = self.popup
        if popup is None:
            return
        popup.update_idletasks()
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        x = self.widget.winfo_rootx() + self.widget.winfo_width() - width
        y = self.widget.winfo_rooty() - height - self.window.dp(8)
        x = max(0, min(x, self.widget.winfo_screenwidth() - width))
        y = max(0, y)
        popup.geometry(f"+{x}+{y}")


def letter_spaced(parent: tk.Misc, text: str, font: tkfont.Font, color: str, spacing: int) -> tk.Canvas:
    """A word with extra space between its letters (a Label cannot do that)."""
    height = font.metrics("linespace")
    canvas = tk.Canvas(parent, height=height, bg=theme.BACKGROUND, highlightthickness=0, bd=0)
    x = 0
    for letter in text:
        canvas.create_text(x, height // 2, text=letter, font=font, fill=color, anchor="w")
        x += font.measure(letter) + spacing
    canvas.configure(width=max(1, x - spacing))
    return canvas


def rounded_rectangle(
    canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, radius: float, **options: object
) -> int:
    """A rectangle with round corners (a smoothed polygon)."""
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    points = (
        x1 + radius, y1, x2 - radius, y1, x2, y1, x2, y1 + radius,
        x2, y2 - radius, x2, y2, x2 - radius, y2, x1 + radius, y2,
        x1, y2, x1, y2 - radius, x1, y1 + radius, x1, y1,
    )  # fmt: skip
    return canvas.create_polygon(points, smooth=True, **options)


def orb_icon(root: tk.Misc, size: int) -> tk.PhotoImage:
    """The window icon: the idle orb, drawn pixel by pixel."""
    background = from_hex(theme.BACKGROUND)
    drawing = render(look(IDLE, IDLE_PERIOD / 4), background, glow_steps=12, core_steps=10)  # at its brightest
    half = size / 2
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            color = theme.BACKGROUND
            for disc in reversed(drawing.discs):  # smallest first
                dx = (x + 0.5 - half) / half - disc.dx
                dy = (y + 0.5 - half) / half - disc.dy
                if dx * dx + dy * dy <= disc.radius * disc.radius:
                    color = disc.color
                    break
            row.append(color)
        rows.append("{" + " ".join(row) + "}")
    image = tk.PhotoImage(master=root, width=size, height=size)
    image.put(" ".join(rows))
    return image



def _display_scale(root: tk.Misc) -> float:
    """1.0 at 100% display scaling, 1.5 at 150%, and so on."""
    try:
        scale = float(root.winfo_fpixels("1i")) / 96.0
    except (tk.TclError, ValueError):  # pragma: no cover
        return 1.0
    return min(3.0, max(1.0, scale))


def _style_scrollbar(root: tk.Misc, thickness: int) -> None:
    """A slim dark scrollbar without arrows."""
    style = ttk.Style(root)
    try:
        style.theme_use("clam")  # the only built-in theme whose scrollbar colours can be changed everywhere
    except tk.TclError:  # pragma: no cover
        return
    style.layout(
        "Neon.Vertical.TScrollbar",
        [("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})],
    )
    style.configure(
        "Neon.Vertical.TScrollbar",
        troughcolor=theme.BACKGROUND,
        background=theme.BORDER,
        bordercolor=theme.BACKGROUND,
        lightcolor=theme.BORDER,
        darkcolor=theme.BORDER,
        arrowcolor=theme.BORDER,
        gripcount=0,
        width=thickness,
        arrowsize=thickness,
    )
    style.map("Neon.Vertical.TScrollbar", background=[("active", theme.TEXT_FAINT), ("pressed", theme.TEXT_FAINT)])

