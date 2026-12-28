"""Tests for preferences module."""
import json
import unittest
from unittest.mock import patch

from Foundation import NSDictionary


class MemoryDefaults:
    """NSUserDefaults-shaped store that never touches any system domain."""

    def __init__(self):
        self.values = {}
        self.registered = {}
        self.domains = {}

    def registerDefaults_(self, values):
        self.registered.update(values)

    def objectForKey_(self, key):
        return self.values.get(key, self.registered.get(key))

    def setObject_forKey_(self, value, key):
        self.values[key] = value

    def removeObjectForKey_(self, key):
        self.values.pop(key, None)

    def persistentDomainForName_(self, name):
        values = self.values if name == "vvrite-test" else self.domains.get(name)
        return NSDictionary.dictionaryWithDictionary_(values) if values else None

    def setPersistentDomain_forName_(self, values, name):
        self.domains[name] = dict(values)

    def synchronize(self):
        return True


class TestPreferences(unittest.TestCase):
    def setUp(self):
        self.defaults = MemoryDefaults()
        defaults_patch = patch("vvrite.preferences.NSUserDefaults")
        defaults_class = defaults_patch.start()
        defaults_class.standardUserDefaults.return_value = self.defaults
        self.addCleanup(defaults_patch.stop)
        bundle_patch = patch("vvrite.preferences.NSBundle")
        bundle_class = bundle_patch.start()
        bundle_class.mainBundle.return_value.bundleIdentifier.return_value = "vvrite-test"
        self.addCleanup(bundle_patch.stop)
        process_patch = patch("vvrite.preferences.NSProcessInfo")
        process_class = process_patch.start()
        process_class.processInfo.return_value.processName.return_value = "vvrite-test"
        self.addCleanup(process_patch.stop)

    def test_default_hotkey_keycode(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.hotkey_keycode, 0x31)

    def test_default_hotkey_modifiers(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        from Quartz import kCGEventFlagMaskAlternate
        expected = int(kCGEventFlagMaskAlternate)
        self.assertEqual(prefs.hotkey_modifiers, expected)

    def test_default_mic_device_is_none(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertIsNone(prefs.mic_device)

    def test_default_retract_last_dictation_enabled(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertFalse(prefs.retract_last_dictation_enabled)

    def test_default_retract_hotkey(self):
        from vvrite.preferences import Preferences
        from Quartz import kCGEventFlagMaskAlternate, kCGEventFlagMaskShift

        prefs = Preferences()
        self.assertEqual(prefs.retract_hotkey_keycode, 0x06)
        self.assertEqual(
            prefs.retract_hotkey_modifiers,
            int(kCGEventFlagMaskAlternate | kCGEventFlagMaskShift),
        )

    def test_default_recording_mode_is_toggle(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.recording_mode, "toggle")

    def test_set_recording_mode(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.recording_mode = "hold"
        self.assertEqual(prefs.recording_mode, "hold")
        prefs.recording_mode = "toggle"
        self.assertEqual(prefs.recording_mode, "toggle")

    def test_default_ptt_hotkey(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.ptt_hotkey_keycode, 0x36)  # Right Command
        self.assertEqual(prefs.ptt_hotkey_modifiers, 0)

    def test_set_ptt_hotkey(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.ptt_hotkey_keycode = 0x3D  # Right Option
        prefs.ptt_hotkey_modifiers = 0
        self.assertEqual(prefs.ptt_hotkey_keycode, 0x3D)
        self.assertEqual(prefs.ptt_hotkey_modifiers, 0)

    def test_recording_mode_persists_across_instances(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.recording_mode = "hold"
        self.assertEqual(Preferences().recording_mode, "hold")

    def test_default_max_tokens(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.max_tokens, 128000)

    def test_default_model_id(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.model_id, "mlx-community/Qwen3-ASR-1.7B-8bit")

    def test_default_sounds(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.sound_start, "Glass")
        self.assertEqual(prefs.sound_stop, "Purr")

    def test_default_launch_at_login(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertFalse(prefs.launch_at_login)

    def test_set_and_get_hotkey_keycode(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.hotkey_keycode = 0x00  # 'A'
        self.assertEqual(prefs.hotkey_keycode, 0x00)

    def test_set_and_get_mic_device(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.mic_device = "Blue Yeti"
        self.assertEqual(prefs.mic_device, "Blue Yeti")

    def test_set_retract_preferences(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.retract_last_dictation_enabled = True
        prefs.retract_hotkey_keycode = 0x06  # Z
        prefs.retract_hotkey_modifiers = 1 << 20

        self.assertTrue(prefs.retract_last_dictation_enabled)
        self.assertEqual(prefs.retract_hotkey_keycode, 0x06)
        self.assertEqual(prefs.retract_hotkey_modifiers, 1 << 20)

    def test_set_mic_device_to_none(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.mic_device = "Blue Yeti"
        prefs.mic_device = None
        self.assertIsNone(prefs.mic_device)

    def test_default_onboarding_completed(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertFalse(prefs.onboarding_completed)

    def test_set_onboarding_completed(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.onboarding_completed = True
        self.assertTrue(prefs.onboarding_completed)

    def test_default_custom_words(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.custom_words, "")

    def test_set_custom_words(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.custom_words = "MLX, Qwen, vvrite"
        self.assertEqual(prefs.custom_words, "MLX, Qwen, vvrite")

    def test_custom_words_persist_across_instances(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.custom_words = "MLX, Qwen, vvrite"

        reloaded = Preferences()
        self.assertEqual(reloaded.custom_words, "MLX, Qwen, vvrite")

    def test_migrates_custom_words_from_legacy_python_domain(self):
        defaults = self.defaults
        defaults.setPersistentDomain_forName_(
            {"custom_words": "legacy term"}, "python3"
        )

        from vvrite.preferences import Preferences

        prefs = Preferences()
        self.assertEqual(prefs.custom_words, "legacy term")

    def test_migrates_custom_words_from_old_bundle_identifier(self):
        defaults = self.defaults
        defaults.setPersistentDomain_forName_(
            {"custom_words": "old bundle term"}, "com.vvrite.app"
        )

        from vvrite.preferences import Preferences

        prefs = Preferences()
        self.assertEqual(prefs.custom_words, "old bundle term")

    def test_default_auto_update_check(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertTrue(prefs.auto_update_check)

    def test_set_auto_update_check(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.auto_update_check = False
        self.assertFalse(prefs.auto_update_check)

    def test_default_start_volume(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.start_volume, 1.0)

    def test_default_stop_volume(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.stop_volume, 1.0)

    def test_set_start_volume(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.start_volume = 0.5
        self.assertAlmostEqual(prefs.start_volume, 0.5)

    def test_set_stop_volume(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.stop_volume = 0.3
        self.assertAlmostEqual(prefs.stop_volume, 0.3)

    def test_default_ui_language_is_none(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertIsNone(prefs.ui_language)

    def test_set_ui_language(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.ui_language = "ko"
        self.assertEqual(prefs.ui_language, "ko")

    def test_set_ui_language_to_none(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.ui_language = "ko"
        prefs.ui_language = None
        self.assertIsNone(prefs.ui_language)

    def test_default_asr_language(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.asr_language, "auto")

    def test_set_asr_language(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.asr_language = "ko"
        self.assertEqual(prefs.asr_language, "ko")

    def test_project_vocabulary_defaults_do_not_enable_a_project(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        self.assertEqual(prefs.project_vocabularies, [])
        self.assertEqual(prefs.active_vocabulary_id, "")

    def test_project_vocabulary_round_trip_and_detached_read(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.project_vocabularies = [
            {"id": "alpha", "name": " 프로젝트 A ", "words": "useAuth\nrefreshToken, useAuth"}
        ]
        prefs.active_vocabulary_id = "alpha"
        reloaded = Preferences()
        self.assertEqual(reloaded.project_vocabularies, [
            {"id": "alpha", "name": "프로젝트 A", "words": "useAuth, refreshToken"}
        ])
        self.assertEqual(reloaded.active_vocabulary_id, "alpha")
        self.assertIsInstance(self.defaults.values["project_vocabularies"], str)
        edited = reloaded.project_vocabularies
        edited[0]["words"] = "changed"
        self.assertEqual(prefs.project_vocabularies[0]["words"], "useAuth, refreshToken")

    def test_malformed_project_storage_recovers_valid_entries(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        valid = {"id": "a", "name": "A", "words": "useAuth"}
        for raw in ("{", "null", "42", "{}", [valid]):
            with self.subTest(raw=raw):
                self.defaults.values["project_vocabularies"] = raw
                self.assertEqual(prefs.project_vocabularies, [])
        self.defaults.values["project_vocabularies"] = json.dumps([
            None, {}, valid, {**valid, "words": "duplicate"},
            {"id": "b", "name": "B", "words": 123},
        ])
        self.assertEqual(prefs.project_vocabularies, [valid])

    def test_active_project_never_substitutes_another_profile(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.project_vocabularies = [{"id": "a", "name": "A", "words": "useAuth"}]
        for value in ("missing", None, ["a"]):
            self.defaults.values["active_vocabulary_id"] = value
            self.assertEqual(prefs.active_vocabulary_id, "")
            prefs.active_vocabulary_id = value
            self.assertEqual(self.defaults.values["active_vocabulary_id"], "")
        prefs.active_vocabulary_id = "a"
        prefs.project_vocabularies = []
        self.assertEqual(prefs.active_vocabulary_id, "")
        self.assertEqual(self.defaults.values["active_vocabulary_id"], "")

    def test_project_edit_preserves_selection_and_global_preferences(self):
        from vvrite.preferences import Preferences
        prefs = Preferences()
        prefs.custom_words = "GlobalTerm"
        prefs.asr_language = "auto"
        prefs.project_vocabularies = [{"id": "a", "name": "A", "words": "useAuth"}]
        prefs.active_vocabulary_id = "a"
        prefs.project_vocabularies = [{"id": "a", "name": "Renamed", "words": "refreshToken"}]
        self.assertEqual(prefs.active_vocabulary_id, "a")
        self.assertEqual(prefs.custom_words, "GlobalTerm")
        self.assertEqual(prefs.asr_language, "auto")

    def test_current_value_wins_over_legacy_domain(self):
        from vvrite.preferences import Preferences
        self.defaults.values["custom_words"] = "current term"
        self.defaults.setPersistentDomain_forName_({"custom_words": "legacy term"}, "python3")
        self.assertEqual(Preferences().custom_words, "current term")

    def test_recording_snapshot_retries_profile_created_between_defaults_reads(self):
        from vvrite.preferences import Preferences
        from vvrite.vocabulary import project_words_for_preferences

        prefs = Preferences()
        old = {"id": "old", "name": "Old", "words": "oldTerm"}
        new = {"id": "new", "name": "New", "words": "newTerm"}
        prefs.project_vocabularies = [old]
        prefs.active_vocabulary_id = "old"
        original_get = self.defaults.objectForKey_
        switched = False

        def interleaved_read(key):
            nonlocal switched
            value = original_get(key)
            if key == "project_vocabularies" and not switched:
                # Settings completes a create/select while the recording
                # worker still holds the previously read profile list.
                switched = True
                self.defaults.values.update(
                    project_vocabularies=json.dumps([old, new]),
                    active_vocabulary_id="new",
                )
            return value

        with patch.object(self.defaults, "objectForKey_", side_effect=interleaved_read):
            self.assertEqual(project_words_for_preferences(prefs), "newTerm")
        self.assertTrue(switched)
        self.assertEqual(prefs.active_vocabulary_id, "new")

if __name__ == "__main__":
    unittest.main()
