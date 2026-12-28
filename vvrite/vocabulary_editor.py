"""Small native sheet for explicit project spelling hints."""

import uuid
import unicodedata

import objc
from AppKit import (
    NSObject,
    NSWindow,
    NSWindowStyleMaskTitled,
    NSBackingStoreBuffered,
    NSMakeRect,
    NSTextField,
    NSTextView,
    NSScrollView,
    NSFont,
    NSColor,
    NSButton,
    NSBezelStyleRounded,
    NSBezelBorder,
    NSAlert,
    NSAlertFirstButtonReturn,
)

from vvrite.locales import t
from vvrite.vocabulary import (
    MAX_PROFILES,
    MAX_PROJECT_WORDS,
    MAX_PROJECT_CHARS,
    MAX_PROFILE_NAME_CHARS,
    normalize_project_words,
)


class VocabularyEditor(NSObject):
    @objc.python_method
    def configure(self, prefs, profile_id, on_change):
        self._prefs = prefs
        self._profile_id = profile_id
        self._on_change = on_change
        self._parent = None
        self._window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, 540, 440),
            NSWindowStyleMaskTitled,
            NSBackingStoreBuffered,
            False,
        )
        self._window.setReleasedWhenClosed_(False)
        self._window.setTitle_(t("settings.vocabulary.title"))
        content = self._window.contentView()
        profile = next(
            (item for item in prefs.project_vocabularies if item["id"] == profile_id),
            None,
        )
        self._label(content, "name", 394)
        self._name = NSTextField.alloc().initWithFrame_(NSMakeRect(24, 360, 492, 26))
        self._name.setStringValue_(profile["name"] if profile else "")
        self._name.setAccessibilityLabel_(t("settings.vocabulary.name"))
        content.addSubview_(self._name)

        self._label(content, "words", 320)
        hint = NSTextField.wrappingLabelWithString_(t(
            "settings.vocabulary.hint", words=MAX_PROJECT_WORDS, chars=MAX_PROJECT_CHARS
        ))
        hint.setFrame_(NSMakeRect(24, 276, 492, 40))
        hint.setFont_(NSFont.systemFontOfSize_(11))
        hint.setTextColor_(NSColor.secondaryLabelColor())
        content.addSubview_(hint)

        self._scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(24, 116, 492, 154))
        self._scroll.setBorderType_(NSBezelBorder)
        self._scroll.setHasVerticalScroller_(True)
        self._scroll.setAutohidesScrollers_(True)
        self._words = NSTextView.alloc().initWithFrame_(NSMakeRect(0, 0, 472, 152))
        self._words.setRichText_(False)
        self._words.setFont_(NSFont.monospacedSystemFontOfSize_weight_(12, 0))
        self._words.setTextContainerInset_((8, 8))
        self._words.setVerticallyResizable_(True)
        self._words.setHorizontallyResizable_(False)
        self._words.setAutoresizingMask_(2)  # NSViewWidthSizable
        self._words.textContainer().setWidthTracksTextView_(True)
        self._words.setAutomaticQuoteSubstitutionEnabled_(False)
        self._words.setAutomaticDashSubstitutionEnabled_(False)
        self._words.setAutomaticTextReplacementEnabled_(False)
        self._words.setAutomaticSpellingCorrectionEnabled_(False)
        self._words.setAutomaticTextCompletionEnabled_(False)
        self._words.setContinuousSpellCheckingEnabled_(False)
        self._words.setString_(profile["words"] if profile else "")
        self._words.setAccessibilityLabel_(t("settings.vocabulary.words"))
        self._scroll.setDocumentView_(self._words)
        content.addSubview_(self._scroll)

        self._error = NSTextField.wrappingLabelWithString_("")
        self._error.setFrame_(NSMakeRect(24, 64, 492, 44))
        self._error.setFont_(NSFont.systemFontOfSize_(11))
        self._error.setTextColor_(NSColor.systemRedColor())
        content.addSubview_(self._error)
        self._delete = self._button(content, "delete", 24, "deleteProject:")
        self._delete.setHidden_(profile is None)
        cancel = self._button(content, "cancel", 302, "cancel:")
        cancel.setKeyEquivalent_("\x1b")
        self._save = self._button(content, "save", 412, "save:")
        self._save.setKeyEquivalent_("\r")
        self._window.setInitialFirstResponder_(self._name)

    @objc.python_method
    def _label(self, content, key, y):
        label = NSTextField.labelWithString_(t(f"settings.vocabulary.{key}"))
        label.setFrame_(NSMakeRect(24, y, 492, 20))
        label.setFont_(NSFont.boldSystemFontOfSize_(12))
        content.addSubview_(label)

    @objc.python_method
    def _button(self, content, key, x, action):
        button = NSButton.alloc().initWithFrame_(NSMakeRect(x, 24, 104, 28))
        button.setTitle_(t(f"settings.vocabulary.{key}"))
        button.setBezelStyle_(NSBezelStyleRounded)
        button.setTarget_(self)
        button.setAction_(action)
        content.addSubview_(button)
        return button

    @objc.python_method
    def present(self, parent):
        self._parent = parent
        parent.beginSheet_completionHandler_(self._window, None)

    @objc.python_method
    def _finish(self):
        if self._parent is not None:
            self._parent.endSheet_(self._window)
            self._parent = None
        self._window.orderOut_(None)
        self._on_change()

    @objc.typedSelector(b"v@:@")
    def cancel_(self, sender):
        self._finish()

    @objc.typedSelector(b"v@:@")
    def save_(self, sender):
        name = unicodedata.normalize("NFC", str(self._name.stringValue()).strip())
        if not name or len(name) > MAX_PROFILE_NAME_CHARS or any(
            unicodedata.category(char).startswith("C") for char in name
        ):
            self._error.setStringValue_(t(
                "settings.vocabulary.invalid_name", chars=MAX_PROFILE_NAME_CHARS
            ))
            return
        try:
            words = normalize_project_words(str(self._words.string()))
        except ValueError:
            self._error.setStringValue_(t(
                "settings.vocabulary.invalid_words", words=MAX_PROJECT_WORDS,
                chars=MAX_PROJECT_CHARS,
            ))
            return
        profiles = self._prefs.project_vocabularies
        existing = next(
            (i for i, item in enumerate(profiles) if item["id"] == self._profile_id),
            None,
        )
        if existing is None and len(profiles) >= MAX_PROFILES:
            self._error.setStringValue_(t("settings.vocabulary.limit", count=MAX_PROFILES))
            return
        profile_id = self._profile_id or uuid.uuid4().hex
        profile = {"id": profile_id, "name": name, "words": words}
        if existing is None:
            profiles.append(profile)
        else:
            profiles[existing] = profile
        self._prefs.project_vocabularies = profiles
        self._prefs.active_vocabulary_id = profile_id
        self._finish()

    @objc.typedSelector(b"v@:@")
    def deleteProject_(self, sender):
        alert = NSAlert.alloc().init()
        alert.setMessageText_(t("settings.vocabulary.delete_title"))
        alert.setInformativeText_(t("settings.vocabulary.delete_hint"))
        alert.addButtonWithTitle_(t("settings.vocabulary.delete"))
        alert.addButtonWithTitle_(t("settings.vocabulary.cancel"))
        alert.beginSheetModalForWindow_completionHandler_(
            self._window, self._delete_confirmed
        )

    @objc.python_method
    def _delete_confirmed(self, response):
        if response != NSAlertFirstButtonReturn:
            return
        self._prefs.project_vocabularies = [
            item for item in self._prefs.project_vocabularies
            if item["id"] != self._profile_id
        ]
        self._finish()
