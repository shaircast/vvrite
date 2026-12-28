"""Choosing a recognition model in Settings and the setup wizard."""

from contextlib import contextmanager
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import httpx
from AppKit import NSApplication, NSMakeRect, NSPopUpButton, NSTextField
from huggingface_hub.errors import LocalEntryNotFoundError, OfflineModeIsEnabled

from vvrite import main, model_choices, onboarding, settings, tinyasr, transcriber
from vvrite.locales import set_locale, t
from vvrite.model_adapter import MODEL_ID as QWEN


def make_prefs(**options):
    return SimpleNamespace(**{"model_id": QWEN, "asr_language": "auto", "ui_language": "ko",
                              "onboarding_completed": True, **options})


class LocaleTestCase(unittest.TestCase):
    def setUp(self):
        NSApplication.sharedApplication()
        set_locale("en")
        available = patch.object(tinyasr, "is_available", return_value=True)
        self.available = available.start()
        self.addCleanup(available.stop)


class TestModelChoices(LocaleTestCase):
    def ids(self, current):
        return [choice[0] for choice in model_choices.model_choices(current, "auto")]

    def test_offers_tinyasr_only_when_built_but_always_shows_the_current_model(self):
        self.assertEqual(self.ids(QWEN), [QWEN, tinyasr.MODEL_ID])
        self.available.return_value = False
        self.assertEqual(self.ids(QWEN), [QWEN])
        self.assertEqual(self.ids(tinyasr.MODEL_ID), [QWEN, tinyasr.MODEL_ID])
        self.assertEqual(self.ids("/my/model"), [QWEN, "/my/model"])

    def test_tinyasr_size_depends_on_the_recognition_language(self):
        for language, title in (("auto", "TinyASR (300 MB)"), ("ko", "TinyASR (40 MB)")):
            choices = model_choices.model_choices(QWEN, language)
            self.assertEqual([choice[1] for choice in choices],
                             ["Qwen3-ASR 1.7B (2.3 GB)", title])


class TestAppModelSwitch(unittest.TestCase):
    def setUp(self):
        self.prefs = make_prefs()
        for name in ("Recorder", "NSLog", "HotkeyManager", "NSAlert"):
            patcher = patch.object(main, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        for target, name in ((main, "Preferences"), (main.updater, "SparkleUpdater"),
                             (main.transcriber, "load"), (main.transcriber, "is_model_cached"),
                             (main.threading, "Thread")):
            patcher = patch.object(target, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.Preferences.return_value = self.prefs
        self.is_model_cached.return_value = False
        self.app = main.AppDelegate.alloc().init()
        self.app._status_bar = Mock()
        self.app._hotkey = Mock()
        self.app._model_activity = None
        self.dispatched = []
        self.app.performSelectorOnMainThread_withObject_waitUntilDone_ = (
            lambda selector, value, wait: self.dispatched.append((selector, value)))
        self.done = Mock()

    def run_worker(self):
        call = self.Thread.call_args
        call.kwargs["target"](*call.kwargs["args"])
        selector, error = self.dispatched.pop()
        self.assertEqual(selector, "modelSwitched:")
        self.app.modelSwitched_(error)

    def test_choice_is_saved_only_after_loading(self):
        self.assertTrue(self.app.switchModel(tinyasr.MODEL_ID, "ja", self.done))
        self.assertEqual(self.app.modelChoice(), (tinyasr.MODEL_ID, "ja", "downloading"))
        self.assertEqual((self.prefs.model_id, self.prefs.asr_language), (QWEN, "auto"))
        self.assertFalse(self.app.switchModel(QWEN, "ko", self.done), "one load at a time")

        self.run_worker()
        target = self.load.call_args.args[0]
        self.assertEqual((target.model_id, target.asr_language), (tinyasr.MODEL_ID, "ja"))
        self.assertEqual((self.prefs.model_id, self.prefs.asr_language), (tinyasr.MODEL_ID, "ja"))
        self.assertEqual(self.app.modelChoice(), (tinyasr.MODEL_ID, "ja", None))
        self.done.assert_called_once_with()
        self.HotkeyManager.assert_not_called()

    def test_failure_keeps_the_current_model_and_is_reported(self):
        self.load.side_effect = OSError("offline")
        self.app.switchModel(tinyasr.MODEL_ID, "ja", self.done)
        self.run_worker()
        self.assertEqual((self.prefs.model_id, self.prefs.asr_language), (QWEN, "auto"))
        self.assertEqual(self.app.modelChoice(), (QWEN, "auto", None))
        self.done.assert_called_once_with()
        alert = self.NSAlert.alloc.return_value.init.return_value
        alert.setInformativeText_.assert_called_once_with("offline")

    def test_switching_recovers_an_app_whose_model_failed_at_startup(self):
        self.app._hotkey = None
        self.app.switchModel(tinyasr.MODEL_ID, "ko", self.done)
        self.run_worker()
        self.HotkeyManager.assert_called_once_with(self.app)
        self.app._status_bar.setStatus_.assert_called_with("ready")

    def test_not_available_before_the_app_is_first_ready(self):
        # Setup wizard, waiting for permissions, or the startup load: switching
        # then would install the hotkey before Accessibility access is granted.
        for finish in ("_onboarding_finished", "modelDidLoad_"):
            with self.subTest(finish=finish):
                app = main.AppDelegate.alloc().init()
                app._status_bar = Mock()
                self.assertFalse(app.switchModel(tinyasr.MODEL_ID, "ko", self.done))
                if finish == "modelDidLoad_":
                    app._all_permissions_granted()
                    self.assertFalse(app.switchModel(tinyasr.MODEL_ID, "ko", self.done))
                    app.modelDidLoad_(None)
                else:
                    app._onboarding_finished()
                self.assertTrue(app.switchModel(tinyasr.MODEL_ID, "ko", self.done))

    def test_available_after_the_startup_load_is_given_up(self):
        app = main.AppDelegate.alloc().init()
        app._status_bar = Mock()
        app.showModelError_("broken")  # the mocked alert answers "Dismiss"
        self.assertTrue(app.switchModel(tinyasr.MODEL_ID, "ko", self.done))


class TestErrorText(LocaleTestCase):
    def test_a_missing_connection_is_explained_in_the_app_language(self):
        set_locale("ko")
        for error in (LocalEntryNotFoundError("x"), OfflineModeIsEnabled("x"),
                      httpx.ReadTimeout("x"),
                      RuntimeError("Cannot send a request, as the client has been closed.")):
            self.assertEqual(transcriber.error_text(error),
                             "모델을 다운로드하지 못했습니다. 인터넷 연결을 확인하세요.")
        self.assertEqual(transcriber.error_text(OSError("disk full")), "disk full")
        self.assertEqual(transcriber.error_text(MemoryError()), "MemoryError")


class TestSettingsPicker(LocaleTestCase):
    def setUp(self):
        super().setUp()
        self.prefs = make_prefs()
        self.controller = settings.SettingsWindowController.alloc().init()
        self.controller._prefs = self.prefs
        self.controller._model_choices = []
        frame = NSMakeRect(0, 0, 300, 24)
        for name, titles in (
            ("_model_popup", []),
            ("_asr_lang_popup", ["Automatic"] + [n for _, n in settings.SUPPORTED_LANGUAGES]),
        ):
            popup = NSPopUpButton.alloc().initWithFrame_pullsDown_(frame, False)
            popup.addItemsWithTitles_(titles)
            setattr(self.controller, name, popup)
        self.controller._model_hint = NSTextField.labelWithString_("")

        self.activity = None
        self.delegate = SimpleNamespace(
            switchModel=Mock(return_value=True),
            modelChoice=lambda: (self.prefs.model_id, self.prefs.asr_language, self.activity))
        app = MagicMock()
        app.delegate.return_value = self.delegate
        patcher = patch.object(settings, "NSApp", app)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.controller._refresh_model_controls()

    def choose(self, popup, index, action):
        popup.selectItemAtIndex_(index)
        action(popup)

    def test_model_choice_is_requested_not_saved(self):
        popup = self.controller._model_popup
        self.choose(popup, 1, self.controller.modelChanged_)
        self.delegate.switchModel.assert_called_once_with(
            tinyasr.MODEL_ID, "auto", self.controller._refresh_model_controls)
        self.assertEqual(self.prefs.model_id, QWEN)
        self.assertEqual(popup.indexOfSelectedItem(), 0, "shows what the app reports")

    def test_reselecting_the_current_model_does_nothing(self):
        self.choose(self.controller._model_popup, 0, self.controller.modelChanged_)
        self.delegate.switchModel.assert_not_called()

    def test_language_reloads_tinyasr_but_not_qwen(self):
        popup = self.controller._asr_lang_popup
        self.choose(popup, 1, self.controller.asrLanguageChanged_)
        self.assertEqual(self.prefs.asr_language, "en")
        self.assertEqual(self.controller._model_popup.itemTitleAtIndex_(1), "TinyASR (40 MB)")
        self.delegate.switchModel.assert_not_called()

        self.prefs.model_id = tinyasr.MODEL_ID
        self.choose(popup, 2, self.controller.asrLanguageChanged_)
        self.assertEqual(self.prefs.asr_language, "en")
        self.assertEqual(self.delegate.switchModel.call_args.args[:2], (tinyasr.MODEL_ID, "ko"))

    def test_describes_the_selected_model(self):
        self.assertEqual(self.controller._model_hint.stringValue(), t("settings.model.qwen_hint"))
        self.prefs.model_id = tinyasr.MODEL_ID
        self.controller._refresh_model_controls()
        self.assertEqual(self.controller._model_hint.stringValue(), t("settings.model.tinyasr_hint"))
        self.assertEqual(self.controller._model_popup.titleOfSelectedItem(), "TinyASR (300 MB)")
        self.prefs.asr_language = "ko"
        self.controller._refresh_model_controls()
        self.assertEqual(self.controller._model_popup.titleOfSelectedItem(), "TinyASR (40 MB)")

    def test_controls_are_locked_and_show_progress_while_loading(self):
        self.activity = "downloading"
        self.controller._refresh_model_controls()
        self.assertFalse(self.controller._model_popup.isEnabled())
        self.assertFalse(self.controller._asr_lang_popup.isEnabled())
        self.assertEqual(self.controller._model_hint.stringValue(), t("onboarding.model.downloading"))


class TestOnboardingPicker(LocaleTestCase):
    def setUp(self):
        super().setUp()
        self.prefs = make_prefs(onboarding_completed=False)
        for name in ("transcriber", "threading"):
            patcher = patch.object(onboarding, name)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.loaded, self.cached = {"qwen"}, set()
        self.transcriber.selected_model.side_effect = lambda prefs: (
            "qwen" if prefs.model_id == QWEN else f"tiny#{prefs.asr_language}")
        self.transcriber.is_model_loaded.side_effect = lambda name: name in self.loaded
        self.transcriber.is_model_cached.side_effect = lambda name: name in self.cached
        self.wizard = onboarding.OnboardingWindowController.alloc()\
            .initWithPreferences_statusBar_onComplete_(self.prefs, Mock(), Mock())
        self.wizard._show_step(onboarding._MODEL)

    def choose(self, popup, index):
        getattr(self.wizard, popup).selectItemAtIndex_(index)
        action = {"_model_popup": "modelChanged_", "_asr_lang_popup": "asrLanguageChanged_"}
        getattr(self.wizard, action[popup])(getattr(self.wizard, popup))

    @contextmanager
    def leave_and_return(self):
        self.wizard._show_step(onboarding._WELCOME)
        yield
        self.wizard._show_step(onboarding._MODEL)

    def started(self):
        """Names of the background functions started since the last call."""
        names = [call.kwargs["target"].__name__ for call in self.threading.Thread.call_args_list]
        self.threading.Thread.reset_mock()
        return names

    def message(self):
        return self.wizard._progress_label.stringValue()

    def test_finishing_requires_the_chosen_model(self):
        self.assertTrue(self.wizard._next_btn.isEnabled())
        self.assertEqual(self.message(), t("onboarding.model.ready"))
        self.assertTrue(self.wizard._download_btn.isHidden())
        self.choose("_model_popup", 1)
        self.assertEqual(self.prefs.model_id, tinyasr.MODEL_ID)
        self.assertEqual(self.wizard._model_popup.indexOfSelectedItem(), 1)
        self.assertFalse(self.wizard._next_btn.isEnabled())
        self.assertFalse(self.wizard._download_btn.isHidden())
        self.assertEqual(self.message(), "")

    def test_language_needs_another_download_only_with_tinyasr(self):
        self.choose("_asr_lang_popup", 2)
        self.assertEqual(self.prefs.asr_language, "ko")
        self.assertEqual(self.wizard._asr_lang_popup.titleOfSelectedItem(), "한국어")
        self.assertTrue(self.wizard._next_btn.isEnabled())
        self.assertEqual(self.started(), [])

        self.choose("_model_popup", 1)
        self.assertEqual(self.wizard._model_popup.titleOfSelectedItem(), "TinyASR (40 MB)")
        self.loaded.add("tiny#ko")
        self.wizard.modelLoadComplete_(None)
        self.assertTrue(self.wizard._next_btn.isEnabled())
        self.started()

        self.choose("_asr_lang_popup", 0)
        self.assertEqual(self.prefs.asr_language, "auto")
        self.assertEqual(self.wizard._model_popup.titleOfSelectedItem(), "TinyASR (300 MB)")
        self.assertFalse(self.wizard._next_btn.isEnabled())
        self.assertFalse(self.wizard._download_btn.isHidden())
        self.assertEqual(self.started(), ["_fetch_model_size"])

    def test_downloaded_choice_is_loaded_without_asking(self):
        self.cached.add("tiny#auto")
        self.choose("_model_popup", 1)
        self.assertEqual(self.started(), ["_do_download"])
        self.assertTrue(self.wizard._download_btn.isHidden())
        self.assertEqual(self.wizard._size_label.stringValue(), "")
        self.assertEqual(self.message(), t("onboarding.model.loading"))
        self.assertFalse(self.wizard._next_btn.isEnabled())

    def test_choices_are_locked_while_downloading(self):
        def check(locked):
            for popup in (self.wizard._model_popup, self.wizard._asr_lang_popup):
                self.assertEqual(popup.isEnabled(), not locked)
            self.assertEqual(self.wizard._progress_bar.isHidden(), not locked)

        self.choose("_model_popup", 1)
        self.started()
        self.wizard.downloadClicked_(None)
        check(locked=True)
        with self.leave_and_return():
            pass
        check(locked=True)
        self.assertTrue(self.wizard._download_btn.isHidden())
        self.assertEqual(self.message(), t("onboarding.model.downloading"))
        self.assertEqual(self.started().count("_do_download"), 1)

        self.wizard.downloadFailed_("offline")
        check(locked=False)
        self.assertEqual(self.message(), "offline")
        self.assertEqual(self.wizard._download_btn.title(), t("common.retry"))
        self.assertFalse(self.wizard._download_btn.isHidden())

    def test_download_may_finish_while_another_step_is_shown(self):
        self.choose("_model_popup", 1)
        self.wizard.downloadClicked_(None)
        with self.leave_and_return():
            self.wizard.downloadComplete_("tiny#auto")
            self.loaded.add("tiny#auto")
            self.wizard.modelLoadComplete_(None)
        self.assertEqual(self.message(), t("onboarding.model.ready"))
        self.assertTrue(self.wizard._next_btn.isEnabled())
        self.assertTrue(self.wizard._model_popup.isEnabled())

    def test_loading_can_be_retried_twice(self):
        for attempt in range(2):
            self.wizard.downloadComplete_("path")
            self.wizard.modelLoadFailed_("broken")
            self.assertEqual(self.message(), "broken")
            self.assertFalse(self.wizard._download_btn.isHidden())
        self.started()
        self.wizard.retryLoad_(None)
        self.assertEqual(self.started(), ["_do_load_model"])
        self.wizard.modelLoadFailed_("broken")
        self.assertEqual(self.message(), t("onboarding.model.failed_after_retries"))
        self.assertTrue(self.wizard._download_btn.isHidden())

    def test_small_downloads_are_shown_in_megabytes(self):
        self.wizard.updateSizeLabel_(str(38 * 1024 ** 2))
        self.assertEqual(self.wizard._size_label.stringValue(), "~38 MB download")
        self.wizard.updateSizeLabel_(str(2 * 1024 ** 3))
        self.assertEqual(self.wizard._size_label.stringValue(), "~2.0 GB download")


if __name__ == "__main__":
    unittest.main()
