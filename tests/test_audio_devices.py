"""Tests for audio device enumeration and resolution."""

import unittest
from unittest.mock import patch

from vvrite import audio_devices


class TestAudioDevices(unittest.TestCase):
    def test_list_input_devices_filters_and_marks_default(self):
        devices = [
            {
                "name": "USB Mic",
                "hostapi": 0,
                "max_input_channels": 2,
                "default_samplerate": 48000.0,
            },
            {
                "name": "Output Only",
                "hostapi": 0,
                "max_input_channels": 0,
                "default_samplerate": 44100.0,
            },
            {
                "name": "USB Mic",
                "hostapi": 1,
                "max_input_channels": 1,
                "default_samplerate": 44100.0,
            },
            {
                "name": "Built-in Mic",
                "hostapi": 0,
                "max_input_channels": 1,
                "default_samplerate": 48000.0,
            },
        ]
        hostapis = [
            {"name": "Core Audio"},
            {"name": "Virtual Audio"},
        ]

        with (
            patch.object(audio_devices, "_query_devices", return_value=devices),
            patch.object(audio_devices, "_query_hostapis", return_value=hostapis),
            patch.object(audio_devices, "_get_default_input_index", return_value=3),
            patch.object(
                audio_devices,
                "_supports_input",
                side_effect=lambda index, device: device["max_input_channels"] > 0,
            ),
        ):
            result = audio_devices.list_input_devices()

        self.assertEqual([device.index for device in result], [0, 2, 3])
        self.assertEqual(result[0].device_id, "Core Audio::USB Mic")
        self.assertEqual(result[1].device_id, "Virtual Audio::USB Mic")
        self.assertEqual(result[0].display_name, "USB Mic (Core Audio)")
        self.assertEqual(result[1].display_name, "USB Mic (Virtual Audio)")
        self.assertEqual(result[2].display_name, "Built-in Mic [Default]")

    def test_resolve_input_device_supports_legacy_name(self):
        devices = [
            audio_devices.AudioInputDevice(
                device_id="Core Audio::USB Mic",
                name="USB Mic",
                display_name="USB Mic",
                index=2,
                hostapi_name="Core Audio",
                default_samplerate=48000,
            )
        ]

        resolved = audio_devices.resolve_input_device("USB Mic", devices)

        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.device_id, "Core Audio::USB Mic")

    def test_get_preferred_input_device_falls_back_to_default_then_first(self):
        devices = [
            audio_devices.AudioInputDevice(
                device_id="Core Audio::External Mic",
                name="External Mic",
                display_name="External Mic",
                index=4,
                hostapi_name="Core Audio",
                default_samplerate=48000,
            ),
            audio_devices.AudioInputDevice(
                device_id="Core Audio::Built-in Mic",
                name="Built-in Mic",
                display_name="Built-in Mic [Default]",
                index=5,
                hostapi_name="Core Audio",
                default_samplerate=44100,
            ),
        ]

        with patch.object(audio_devices, "_get_default_input_index", return_value=5):
            preferred = audio_devices.get_preferred_input_device("missing", devices)
            self.assertEqual(preferred.device_id, "Core Audio::Built-in Mic")

        with patch.object(audio_devices, "_get_default_input_index", return_value=None):
            preferred = audio_devices.get_preferred_input_device("missing", devices[:1])
            self.assertEqual(preferred.device_id, "Core Audio::External Mic")

    def test_list_input_devices_can_refresh_portaudio_device_cache(self):
        with (
            patch.object(audio_devices, "refresh_portaudio_device_list") as refresh_mock,
            patch.object(audio_devices, "_query_devices", return_value=[]),
            patch.object(audio_devices, "_query_hostapis", return_value=[]),
            patch.object(audio_devices, "_get_default_input_index", return_value=None),
        ):
            self.assertEqual(audio_devices.list_input_devices(refresh=True), [])

        refresh_mock.assert_called_once_with()

    def test_recording_probes_selected_device_before_unrelated_inputs(self):
        raw = [dict(name=f"Mic {i}", hostapi=0, max_input_channels=1,
                    default_samplerate=48000) for i in range(8)]
        with (
            patch.object(audio_devices, "_query_devices", return_value=raw),
            patch.object(audio_devices, "_query_hostapis", return_value=[{"name": "Core Audio"}]),
            patch.object(audio_devices, "_get_default_input_index", return_value=0),
            patch.object(audio_devices, "_supports_input", return_value=True) as probe,
        ):
            selected = audio_devices.get_preferred_input_device("Core Audio::Mic 7")
        self.assertEqual(selected.index, 7)
        probe.assert_called_once_with(7, raw[7])

    def test_recording_default_is_fresh_and_invalid_selection_falls_back(self):
        raw = [dict(name=f"Mic {i}", hostapi=0, max_input_channels=1,
                    default_samplerate=48000) for i in range(3)]
        with (
            patch.object(audio_devices, "_query_devices", return_value=raw),
            patch.object(audio_devices, "_query_hostapis", return_value=[{"name": "Core Audio"}]),
            patch.object(audio_devices, "_get_default_input_index", side_effect=[1, 2]),
            patch.object(audio_devices, "_supports_input", side_effect=lambda i, d: i != 0) as probe,
        ):
            first = audio_devices.get_preferred_input_device("Mic 0")
            second = audio_devices.get_preferred_input_device(None)
        self.assertEqual(first.index, 1)
        self.assertEqual(second.index, 2)
        self.assertEqual([c.args[0] for c in probe.call_args_list], [0, 1, 2])

    def test_recording_falls_back_to_first_usable_without_default(self):
        raw = [dict(name=f"Mic {i}", hostapi=0, max_input_channels=1,
                    default_samplerate=48000) for i in range(3)]
        with (
            patch.object(audio_devices, "_query_devices", return_value=raw),
            patch.object(audio_devices, "_query_hostapis", return_value=[{"name": "Core Audio"}]),
            patch.object(audio_devices, "_get_default_input_index", return_value=-1),
            patch.object(audio_devices, "_supports_input", side_effect=lambda i, d: i == 2),
        ):
            self.assertEqual(audio_devices.get_preferred_input_device("missing").index, 2)


if __name__ == "__main__":
    unittest.main()
