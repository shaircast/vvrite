"""Clipboard swap pattern: backup, write, paste, restore."""

import threading
import time
from collections.abc import Callable
from AppKit import NSPasteboard, NSPasteboardItem, NSData, NSPasteboardTypeString
from Quartz import (
    CGEventSourceCreate,
    CGEventCreateKeyboardEvent,
    CGEventSetFlags,
    CGEventPost,
    kCGEventSourceStateHIDSystemState,
    kCGEventFlagMaskCommand,
    kCGHIDEventTap,
)

from vvrite.locales import t
from vvrite.preferences import CLIPBOARD_RESTORE_DELAY

kVK_ANSI_V = 0x09
kVK_Delete = 0x33

# A new recording may start as soon as the previous paste has been posted, but
# its clipboard swap must wait until the previous target has had time to read.
_paste_lock = threading.Lock()


def backup() -> list:
    """Back up all clipboard items (preserves images, rich text, etc.)."""
    pb = NSPasteboard.generalPasteboard()
    items = pb.pasteboardItems()
    if not items:
        return []

    saved = []
    for item in items:
        item_data = {}
        for ptype in item.types():
            data = item.dataForType_(ptype)
            if data is not None:
                item_data[ptype] = NSData.dataWithData_(data)
        saved.append(item_data)
    return saved


def restore(saved: list):
    """Restore clipboard contents from a backup."""
    pb = NSPasteboard.generalPasteboard()
    pb.clearContents()
    if not saved:
        return

    new_items = []
    for item_data in saved:
        pb_item = NSPasteboardItem.alloc().init()
        for ptype, data in item_data.items():
            pb_item.setData_forType_(data, ptype)
        new_items.append(pb_item)
    pb.writeObjects_(new_items)


def _set_text(text: str) -> int:
    pb = NSPasteboard.generalPasteboard()
    change_count = pb.clearContents()
    if not pb.setString_forType_(text, NSPasteboardTypeString):
        raise RuntimeError(t("errors.clipboard_changed"))
    return change_count


def _post_keypress(keycode: int, flags: int = 0):
    source = CGEventSourceCreate(kCGEventSourceStateHIDSystemState)
    down = CGEventCreateKeyboardEvent(source, keycode, True)
    up = CGEventCreateKeyboardEvent(source, keycode, False)
    CGEventSetFlags(down, flags)
    CGEventSetFlags(up, flags)
    CGEventPost(kCGHIDEventTap, down)
    CGEventPost(kCGHIDEventTap, up)


def _simulate_cmd_v():
    _post_keypress(kVK_ANSI_V, kCGEventFlagMaskCommand)


def _simulate_delete_backward(repeat_count: int):
    for _ in range(max(0, repeat_count)):
        _post_keypress(kVK_Delete)


def paste_and_restore(text: str, *, on_paste: Callable[[], None] | None = None):
    """Post Cmd-V, notify the caller promptly, then safely restore the clipboard.

    ``on_paste`` runs on the calling thread after the key events are posted;
    this does not verify that the target app has consumed them. The callback
    should return promptly and must not start another clipboard swap inline.
    """
    with _paste_lock:
        saved = backup()
        change_count = _set_text(text)
        try:
            # setString_forType_ finishes writing before returning. Only the
            # target app's asynchronous read needs a grace period, after Cmd-V.
            _simulate_cmd_v()
            if on_paste is not None:
                on_paste()
        finally:
            time.sleep(CLIPBOARD_RESTORE_DELAY)
            pb = NSPasteboard.generalPasteboard()
            if pb.changeCount() == change_count:
                restore(saved)


def retract_text(text: str) -> bool:
    """Delete a previously inserted text block by sending Delete keypresses."""
    if not text:
        return False

    _simulate_delete_backward(len(text))
    return True
