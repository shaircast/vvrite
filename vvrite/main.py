"""vvrite macOS app — entry point."""

import sys

# Before the other imports: in the packaged app, Python's multiprocessing helper
# is this executable run again, and must not become a second vvrite.
from vvrite.helper_process import run_if_requested

run_if_requested(sys.argv)

import os
import threading
import time
from types import SimpleNamespace

os.environ["TOKENIZERS_PARALLELISM"] = "false"

import objc
from AppKit import (
    NSApplication,
    NSApp,
    NSObject,
    NSApplicationActivationPolicyAccessory,
    NSAlert,
    NSAlertFirstButtonReturn,
    NSWorkspace,
)
from AppKit import NSTimer
from Foundation import NSLog, NSURL
import ApplicationServices

from vvrite import APP_BUNDLE_IDENTIFIER
from vvrite.locales import t
from vvrite.preferences import Preferences
from vvrite.status_bar import StatusBarController
from vvrite.hotkey import HotkeyManager
from vvrite.overlay import OverlayController
from vvrite.onboarding import OnboardingWindowController
from vvrite import transcriber, sounds, updater
from vvrite.recorder import Recorder
from vvrite.dictation import DictationSession
from vvrite.clipboard import paste_and_restore, retract_text
from vvrite.vocabulary import project_words_for_preferences


class AppDelegate(NSObject):
    def init(self):
        self = objc.super(AppDelegate, self).init()
        if self is None:
            return None
        self._prefs = Preferences()
        self._recorder = Recorder()
        self._recording = False
        # Busy until the paste event is posted. Clipboard cleanup is serialized
        # independently, so it need not block the next microphone capture.
        self._busy = False
        self._lock = threading.Lock()
        # Push-to-talk: monotonic timestamp of the current hold's start, and the
        # minimum hold duration that counts as a real recording (shorter holds
        # are treated as accidental taps and discarded).
        self._ptt_start_ts = 0.0
        self._PTT_MIN_HOLD = 0.15
        self._overlay = None
        self._status_bar = None
        self._hotkey = None
        self._settings_wc = None
        self._load_retries = 0
        self._onboarding_wc = None
        self._updater = updater.SparkleUpdater()
        self._last_dictation_text = None
        self._capture_started_at = 0.0
        self._dictation = None
        self._dictation_id = 0
        # What the model loader is doing: None, "downloading" or "loading". Starts
        # busy, so nothing can be switched before setup, permissions and first load.
        self._model_activity = "loading"
        self._model_switch = None  # (model_id, asr_language, on_done) being loaded
        return self

    def applicationDidFinishLaunching_(self, notification):
        # Initialize locale before any UI construction
        from vvrite.locales import set_locale, resolve_system_locale
        ui_lang = self._prefs.ui_language
        if ui_lang is None:
            ui_lang = resolve_system_locale()
        set_locale(ui_lang)

        self._status_bar = StatusBarController.alloc().initWithDelegate_(self)
        self._overlay = OverlayController.alloc().init()
        self._updater.start()

        model_id = transcriber.selected_model(self._prefs)
        if not self._prefs.onboarding_completed or not transcriber.is_model_cached(model_id):
            self._prefs.onboarding_completed = False
            self._onboarding_wc = (
                OnboardingWindowController.alloc()
                .initWithPreferences_statusBar_onComplete_(
                    self._prefs,
                    self._status_bar,
                    self._onboarding_finished,
                )
            )
            self._onboarding_wc.show()
        else:
            self._check_permissions()

    def _onboarding_finished(self):
        """Called when onboarding wizard completes."""
        self._model_ready()

    @objc.python_method
    def _model_ready(self):
        self._model_activity = None
        if self._hotkey is None:
            self._hotkey = HotkeyManager(self)
        self._status_bar.setStatus_("ready")
        NSLog("vvrite ready.")

    def _check_permissions(self):
        """Check all permissions and prompt user step by step."""
        import AVFoundation

        ax_ok = ApplicationServices.AXIsProcessTrustedWithOptions(
            {ApplicationServices.kAXTrustedCheckOptionPrompt: False}
        )
        mic_status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
            AVFoundation.AVMediaTypeAudio
        )
        mic_ok = mic_status == 3  # Authorized

        if ax_ok and mic_ok:
            self._all_permissions_granted()
            return

        # Build permission prompt
        missing = []
        if not ax_ok:
            missing.append(t("alerts.permissions_required.accessibility"))
        if not mic_ok:
            missing.append(t("alerts.permissions_required.microphone"))

        alert = NSAlert.alloc().init()
        alert.setMessageText_(t("alerts.permissions_required.title"))
        alert.setInformativeText_(
            t("alerts.permissions_required.message", permissions="\n".join(missing))
        )
        alert.addButtonWithTitle_(t("common.grant"))
        alert.runModal()

        # Request accessibility first if needed
        if not ax_ok:
            ApplicationServices.AXIsProcessTrustedWithOptions(
                {ApplicationServices.kAXTrustedCheckOptionPrompt: True}
            )

        # Request microphone if needed
        if not mic_ok and mic_status == 0:  # NotDetermined
            AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                AVFoundation.AVMediaTypeAudio, lambda granted: None
            )

        # Poll until all permissions granted
        self._status_bar.setStatus_("waiting_permissions")
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            2.0, self, "pollPermissions:", None, True
        )

    @objc.typedSelector(b"v@:@")
    def pollPermissions_(self, timer):
        import AVFoundation
        ax_ok = ApplicationServices.AXIsProcessTrustedWithOptions(
            {ApplicationServices.kAXTrustedCheckOptionPrompt: False}
        )
        mic_ok = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
            AVFoundation.AVMediaTypeAudio
        ) == 3
        if ax_ok and mic_ok:
            timer.invalidate()
            self._all_permissions_granted()

    def _all_permissions_granted(self):
        self._status_bar.setStatus_("loading_model")
        threading.Thread(target=self._load_model, daemon=True).start()

    def _load_model(self):
        try:
            transcriber.load(self._prefs)
        except Exception as e:
            NSLog(f"Model load failed: {e}")
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "showModelError:", transcriber.error_text(e), True
            )
            return

        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "modelDidLoad:", None, False
        )

    @objc.typedSelector(b"v@:@")
    def showModelError_(self, error_msg):
        self._load_retries += 1
        if self._load_retries > 3:
            self._model_activity = None
            self._status_bar.setStatus_("error_model")
            return
        alert = NSAlert.alloc().init()
        alert.setMessageText_(t("alerts.model_failed.title"))
        alert.setInformativeText_(str(error_msg))
        alert.addButtonWithTitle_(t("common.retry"))
        alert.addButtonWithTitle_(t("common.dismiss"))
        response = alert.runModal()
        if response == NSAlertFirstButtonReturn:
            threading.Thread(target=self._load_model, daemon=True).start()
        else:
            self._model_activity = None
            self._status_bar.setStatus_("error_model")

    @objc.typedSelector(b"v@:@")
    def modelDidLoad_(self, _):
        self._load_retries = 0
        self._model_ready()

    # --- Changing the model from Settings ---

    @objc.python_method
    def modelChoice(self):
        """(model_id, asr_language, activity) for Settings, including a pending change."""
        if self._model_switch is not None:
            return (*self._model_switch[:2], self._model_activity)
        return self._prefs.model_id, self._prefs.asr_language, self._model_activity

    @objc.python_method
    def switchModel(self, model_id, asr_language, on_done):
        """Load another model or model language, and save the choice if that works.

        Until then the current model stays in use. Returns False, changing
        nothing, during another load or before the app is first ready.
        """
        if self._model_activity is not None:
            return False
        target = SimpleNamespace(model_id=model_id, asr_language=asr_language)
        cached = transcriber.is_model_cached(transcriber.selected_model(target))
        self._model_activity = "loading" if cached else "downloading"
        self._model_switch = (model_id, asr_language, on_done)
        if self._hotkey is None:  # no usable model so far
            self._status_bar.setStatus_("loading_model")
        threading.Thread(target=self._switch_model, args=(target,), daemon=True).start()
        return True

    @objc.python_method
    def _switch_model(self, target):
        error = None
        try:
            transcriber.load(target)
        except Exception as e:
            NSLog(f"Model switch failed: {e}")
            error = transcriber.error_text(e)
        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "modelSwitched:", error, False
        )

    @objc.typedSelector(b"v@:@")
    def modelSwitched_(self, error):
        model_id, asr_language, on_done = self._model_switch
        self._model_switch = None
        self._model_activity = None
        if error is None:
            self._prefs.model_id = model_id
            self._prefs.asr_language = asr_language
        if self._hotkey is None:
            if error is None:
                self._model_ready()
            else:
                self._status_bar.setStatus_("error_model")
        on_done()
        if error is not None:
            alert = NSAlert.alloc().init()
            alert.setMessageText_(t("alerts.model_failed.title"))
            alert.setInformativeText_(str(error))
            alert.addButtonWithTitle_(t("common.ok"))
            alert.runModal()

    def toggleRecording(self):
        with self._lock:
            if self._busy:
                return
            if not self._recording:
                self._start_recording()
            else:
                self._stop_recording()

    def startRecordingPTT(self):
        """Push-to-talk key pressed: begin recording (idempotent under repeats)."""
        with self._lock:
            if self._busy:
                return
            if not self._recording:
                self._ptt_start_ts = time.monotonic()
                self._start_recording()

    def stopRecordingPTT(self):
        """Push-to-talk key released: stop and transcribe, or discard a quick tap."""
        with self._lock:
            if not self._recording:
                return
            too_short = (time.monotonic() - self._ptt_start_ts) < self._PTT_MIN_HOLD
            if not too_short:
                self._stop_recording()
                return
            # Accidental tap: discard the recording instead of transcribing silence.
            self._recording = False
            self._busy = True
            if self._dictation:
                self._dictation.cancel()

        try:
            self._recorder.discard()
        except RuntimeError:
            pass

        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "dismissAndResetUI:", None, False
        )

    def _start_recording(self):
        self._recording = True
        requested_at = time.monotonic()
        self._dictation_id += 1
        session_id = self._dictation_id
        # Freeze recognition options for this utterance, including any prefixes
        # processed while the Settings window might still be edited.
        prefs = SimpleNamespace(max_tokens=self._prefs.max_tokens,
                                custom_words=self._prefs.custom_words,
                                asr_language=self._prefs.asr_language,
                                project_words=project_words_for_preferences(self._prefs))
        last_preview_at = 0.0

        def transcribe(samples, rate, **callbacks):
            return transcriber.transcribe_audio(samples, rate, prefs, **callbacks)

        def preview(text):
            nonlocal last_preview_at
            if self._recording or self._dictation_id != session_id:
                return
            now = time.monotonic()
            if now - last_preview_at >= 0.05:
                last_preview_at = now
                self.performSelectorOnMainThread_withObject_waitUntilDone_(
                    "transcriptionPartial:", (session_id, text), False
                )

        self._dictation = DictationSession(transcribe, on_partial=preview)

        def level_cb(level):
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "updateRecordingLevel:", float(level), False
            )

        try:
            self._recorder.start(
                device=self._prefs.mic_device,
                level_callback=level_cb,
                audio_callback=self._dictation.feed,
            )
            self._capture_started_at = time.monotonic()
            NSLog(f"vvrite latency capture_start_ms={(self._capture_started_at - requested_at) * 1000:.1f}")
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "showRecordingUI:", None, False
            )
        except RuntimeError as e:
            self._dictation.cancel()
            self._recording = False
            self._busy = True
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "showErrorUI:", str(e), False
            )

    def _stop_recording(self):
        # Called with _lock held. Keep model work serialized until paste dispatch.
        stopped_at = time.monotonic()
        self._recording = False
        self._busy = True

        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "showTranscribingUI:", None, False
        )

        try:
            audio = self._recorder.stop_audio()
        except RuntimeError as e:
            self._dictation.cancel()
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "showErrorUI:", str(e), False
            )
            return

        if audio is None:
            self._dictation.cancel()
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "transcriptionComplete:", None, False
            )
            return

        threading.Thread(
            target=self._transcribe_and_paste,
            args=(audio, stopped_at, self._dictation),
            daemon=True,
        ).start()

    @objc.python_method
    def _transcribe_and_paste(self, audio, stopped_at, session):
        pasted = False
        try:
            prepared_at = time.monotonic()
            text = session.finish(audio)
            transcribed_at = time.monotonic()
            if text:
                def on_paste():
                    nonlocal pasted
                    pasted = True
                    self._last_dictation_text = text
                    posted_at = time.monotonic()
                    NSLog(
                        f"vvrite latency audio_ms={(prepared_at - stopped_at) * 1000:.1f} "
                        f"finish_ms={(transcribed_at - prepared_at) * 1000:.1f} "
                        f"paste_ms={(posted_at - transcribed_at) * 1000:.1f} "
                        f"stop_to_paste_ms={(posted_at - stopped_at) * 1000:.1f} "
                        f"segments={session.completed_segments} fallback={session.used_fallback}"
                    )
                    self.performSelectorOnMainThread_withObject_waitUntilDone_(
                        "transcriptionComplete:", text, False
                    )

                paste_and_restore(text, on_paste=on_paste)
            else:
                self.performSelectorOnMainThread_withObject_waitUntilDone_(
                    "transcriptionComplete:", None, False
                )
        except Exception as e:
            if pasted:
                # A new recording may already be active. Late cleanup failure
                # must not reset its UI/state or paste the previous text twice.
                NSLog(f"Clipboard cleanup failed: {e}")
                return
            self.performSelectorOnMainThread_withObject_waitUntilDone_(
                "showErrorUI:", str(e), False
            )

    # --- UI update selectors (must run on main thread) ---

    @objc.typedSelector(b"v@:@")
    def showRecordingUI_(self, _):
        sounds.play(self._prefs.sound_start, self._prefs.start_volume)
        self._overlay.showRecording()
        self._status_bar.setStatus_("recording")
        self._status_bar.setRecording_(True)

    @objc.typedSelector(b"v@:@")
    def updateRecordingLevel_(self, level):
        self._overlay._current_level = float(level)

    @objc.typedSelector(b"v@:@")
    def showTranscribingUI_(self, _):
        sounds.play(self._prefs.sound_stop, self._prefs.stop_volume)
        self._overlay.showTranscribing()
        if self._dictation and self._dictation.latest_text:
            self._overlay.showPartial_(self._dictation.latest_text)
        self._status_bar.setStatus_("transcribing")
        self._status_bar.setRecording_(False)

    @objc.typedSelector(b"v@:@")
    def transcriptionPartial_(self, payload):
        session_id, text = payload
        if self._busy and not self._recording and session_id == self._dictation_id:
            self._overlay.showPartial_(text)

    @objc.typedSelector(b"v@:@")
    def showErrorUI_(self, message):
        with self._lock:
            self._busy = False
        self._overlay.showError_(str(message))
        self._status_bar.setStatus_("ready")
        self._status_bar.setRecording_(False)

    @objc.typedSelector(b"v@:@")
    def transcriptionComplete_(self, text):
        with self._lock:
            self._busy = False
        self._overlay.dismiss()
        self._status_bar.setStatus_("ready")

    def cancelRecording(self):
        """Cancel recording: stop mic, discard audio, dismiss overlay."""
        with self._lock:
            if not self._recording:
                return
            self._recording = False
            self._busy = True
            if self._dictation:
                self._dictation.cancel()

        try:
            self._recorder.discard()
        except RuntimeError:
            pass

        self.performSelectorOnMainThread_withObject_waitUntilDone_(
            "dismissAndResetUI:", None, False
        )

    @objc.typedSelector(b"v@:@")
    def dismissAndResetUI_(self, _):
        with self._lock:
            self._busy = False
        self._overlay.dismiss()
        self._status_bar.setStatus_("ready")
        self._status_bar.setRecording_(False)

    def retractLastDictation(self):
        text = self._last_dictation_text
        if (
            not self._prefs.retract_last_dictation_enabled
            or not text
            or self._recording
        ):
            return

        if retract_text(text):
            self._last_dictation_text = None

    # --- Update check ---

    def checkForUpdates(self):
        """Called from menu bar item click."""
        if not self._updater.check_for_updates():
            self._open_external_url(updater.REPOSITORY_RELEASES_URL)

    def autoUpdateCheckEnabled(self) -> bool | None:
        """Return Sparkle's automatic-check setting if Sparkle is available."""
        return self._updater.automatically_checks_for_updates()

    @objc.python_method
    def setAutoUpdateCheckEnabled(self, enabled: bool):
        """Persist automatic-check setting through Sparkle, with source fallback.

        Marked python_method: it is only ever called from Python (settings.py),
        and its name would otherwise map to a zero-argument ObjC selector, which
        strict PyObjC (>=12) rejects as an arity mismatch.
        """
        if not self._updater.set_automatically_checks_for_updates(enabled):
            self._prefs.auto_update_check = enabled

    def _open_external_url(self, url: str) -> bool:
        if not url:
            return False
        ns_url = NSURL.URLWithString_(url)
        if ns_url is None:
            return False
        return bool(NSWorkspace.sharedWorkspace().openURL_(ns_url))

    @objc.typedSelector(b"v@:@")
    def openExternalURL_(self, url):
        self._open_external_url(str(url))

    def openSettings(self):
        from vvrite.settings import SettingsWindowController
        if self._settings_wc is None:
            self._settings_wc = SettingsWindowController.alloc().initWithPreferences_(self._prefs)
        self._settings_wc.showWindow_(None)
        self._settings_wc.window().makeKeyAndOrderFront_(None)
        NSApp.activateIgnoringOtherApps_(True)

    def invalidateSettingsWindow(self):
        """Force settings window to be recreated (after language change)."""
        self._settings_wc = None


def main():
    # Single-instance check: exit immediately if already running
    from AppKit import NSRunningApplication
    running = NSRunningApplication.runningApplicationsWithBundleIdentifier_(
        APP_BUNDLE_IDENTIFIER
    )
    my_pid = os.getpid()
    for r in running:
        if r.processIdentifier() != my_pid:
            sys.exit(0)

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    delegate = AppDelegate.alloc().init()
    app.setDelegate_(delegate)
    app.run()


if __name__ == "__main__":
    main()
