"""Project spellings stay bounded, explicit, and isolated between projects."""

from types import SimpleNamespace
import unittest
import unicodedata

from vvrite.vocabulary import (
    MAX_PROFILES,
    build_system_prompt,
    normalize_profiles,
    parse_terms,
    project_words_for_preferences,
    selected_project_words,
)


class TestProjectVocabulary(unittest.TestCase):
    def test_terms_preserve_identifier_case_symbols_and_korean_spelling(self):
        self.assertEqual(parse_terms(" useAuth, refresh_token\nrefreshToken\r\n한빛API "),
                         ("useAuth", "refresh_token", "refreshToken", "한빛API"))

    def test_terms_normalize_unicode_and_deduplicate_exact_spellings_only(self):
        korean_nfd = unicodedata.normalize("NFD", "한빛")
        self.assertEqual(parse_terms(f"한빛, {korean_nfd}, Qwen, qwen, ,"),
                         ("한빛", "Qwen", "qwen"))

    def test_oversized_or_nontext_terms_are_rejected_not_truncated(self):
        for value in (None, ["useAuth"], "word\x00", "refresh_token\ud800", "a" * 1001,
                      ",".join(f"term{i}" for i in range(51))):
            with self.subTest(value=repr(value)[:60]), self.assertRaises(ValueError):
                parse_terms(value)

    def test_legacy_prompt_is_unchanged_without_project(self):
        for value in ("", " \n", " Qwen, vvrite ", "a\nb, a"):
            with self.subTest(value=value):
                expected = f"Use the following spellings: {value.strip()}" if value.strip() else None
                self.assertEqual(build_system_prompt(value), expected)

    def test_selected_spellings_added_without_translation_or_replacement_rules(self):
        self.assertEqual(build_system_prompt("Qwen", " refresh_token\n한빛API "),
                         "Use the following spellings: refresh_token, 한빛API, Qwen")

    def test_invalid_profile_and_duplicate_id_do_not_leak_into_selection(self):
        profiles = [None, {"id": "bad", "name": "bad", "words": "x" * 1001},
                    {"id": "surrogate", "name": "bad unicode", "words": "term\ud800"},
                    {"id": "a", "name": " A ", "words": "refreshToken\nuseAuth"},
                    {"id": "a", "name": "other", "words": "wrong"},
                    {"id": "b", "name": "B", "words": "refresh_token"}]
        self.assertEqual(normalize_profiles(profiles), [
            {"id": "a", "name": "A", "words": "refreshToken, useAuth"},
            {"id": "b", "name": "B", "words": "refresh_token"},
        ])
        self.assertEqual(selected_project_words(profiles, "b"), "refresh_token")
        self.assertEqual(selected_project_words(profiles, "missing"), "")
        self.assertEqual(selected_project_words(profiles, ""), "")
        self.assertEqual(normalize_profiles({"id": "a"}), [])

    def test_normalized_profiles_are_detached_and_bounded(self):
        profiles = [{"id": str(i), "name": f"Project {i}", "words": "useAuth"}
                    for i in range(MAX_PROFILES + 1)]
        clean = normalize_profiles(profiles)
        self.assertEqual(len(clean), MAX_PROFILES)
        clean[0]["words"] = "changed"
        self.assertEqual(profiles[0]["words"], "useAuth")

    def test_explicit_frozen_words_take_precedence_even_when_empty(self):
        prefs = SimpleNamespace(project_words="", active_vocabulary_id="a",
                                project_vocabularies=[{"id": "a", "name": "A", "words": "useAuth"}])
        self.assertEqual(project_words_for_preferences(prefs), "")
        del prefs.project_words
        self.assertEqual(project_words_for_preferences(prefs), "useAuth")
        self.assertEqual(project_words_for_preferences(SimpleNamespace()), "")

    def test_snapshot_retry_is_bounded_and_never_substitutes_a_project(self):
        class ChangingPreferences:
            reads = 0

            @property
            def project_vocabularies(self):
                self.reads += 1
                return [{"id": str(self.reads), "name": "Project", "words": "wrongTerm"}]

            @property
            def active_vocabulary_id(self):
                # The selection keeps advancing beyond each captured list.
                return str(self.reads + 1)

        prefs = ChangingPreferences()
        self.assertEqual(project_words_for_preferences(prefs), "")
        self.assertEqual(prefs.reads, 2)


if __name__ == "__main__":
    unittest.main()
