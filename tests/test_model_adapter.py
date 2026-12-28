"""Adapter contracts, without loading MLX or model weights."""

import hashlib
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from vvrite import model_adapter


class FakeLoRALinear:
    def __init__(self, output_size):
        self.lora_a = SimpleNamespace(shape=(2048, 8))
        self.lora_b = SimpleNamespace(shape=(8, output_size))
        self.scale = 20.0


def valid_layers():
    return {
        f"model.layers.{index}.self_attn.{projection}": FakeLoRALinear(output)
        for index in range(20, 28)
        for projection, output in (("q_proj", 2048), ("v_proj", 1024))
    }


class TestRevisionOptions(unittest.TestCase):
    def test_only_selected_base_is_pinned(self):
        self.assertEqual(model_adapter.revision_options(model_adapter.MODEL_ID),
                         {"revision": model_adapter.BASE_REVISION})
        for model_id in ("mlx-community/Qwen3-ASR-1.7B-4bit",
                         "mlx-community/Qwen3-ASR-0.6B-8bit", "another-model"):
            with self.subTest(model_id=model_id):
                self.assertEqual(model_adapter.revision_options(model_id), {})


class TestApplySelectedAdapter(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = self.folder / "base"
        self.base.mkdir()
        self.base_config = self.base / "config.json"
        self.base_config.write_bytes(b"compatible base fixture")
        self.bundle = self.folder / "adapter"
        self.bundle.mkdir()
        self.files = {
            "adapters.safetensors": b"adapter weight fixture",
            "adapter_config.json": b"adapter configuration fixture",
        }
        for name, content in self.files.items():
            (self.bundle / name).write_bytes(content)
        self.enterContext(patch.multiple(
            model_adapter, ADAPTER_DIRECTORY=self.bundle,
            BASE_CONFIG_SHA256=hashlib.sha256(self.base_config.read_bytes()).hexdigest(),
            ADAPTER_SHA256=hashlib.sha256(self.files["adapters.safetensors"]).hexdigest(),
            ADAPTER_CONFIG_SHA256=hashlib.sha256(self.files["adapter_config.json"]).hexdigest(),
        ))
        self.layers = valid_layers()
        self.backend = SimpleNamespace(named_modules=lambda: self.layers.items(), eval=MagicMock())
        self.model = object()
        self.get_backend = self.enterContext(patch(
            "vvrite.qwen_inference._qwen_backend", return_value=self.backend))
        self.load_adapters = MagicMock()
        lora_module = ModuleType("mlx_lm.tuner.lora")
        lora_module.LoRALinear = FakeLoRALinear
        utils_module = ModuleType("mlx_lm.tuner.utils")
        utils_module.load_adapters = self.load_adapters
        self.enterContext(patch.dict(sys.modules, {
            "mlx_lm.tuner.lora": lora_module,
            "mlx_lm.tuner.utils": utils_module,
        }))

    def apply(self):
        return model_adapter.apply_selected_adapter(self.model, str(self.base))

    def assert_not_applied(self):
        self.assertFalse(hasattr(self.backend, "_vvrite_adapter_version"))
        self.backend.eval.assert_not_called()

    def test_valid_bundle_attaches_to_backend_and_is_idempotent(self):
        self.layers["audio_tower.base_layer"] = object()
        self.assertTrue(self.apply())
        self.assertTrue(self.apply())
        self.load_adapters.assert_called_once_with(self.backend, str(self.bundle))
        self.backend.eval.assert_called_once_with()
        self.assertEqual(self.backend._vvrite_adapter_version, model_adapter.ADAPTER_VERSION)

    def test_other_or_missing_base_config_skips_before_adapter_import(self):
        for content in (b'{"quantization":{"bits":4}}', b'{"hidden_size":1024}', None):
            with self.subTest(content=content):
                if content is None:
                    self.base_config.unlink()
                else:
                    self.base_config.write_bytes(content)
                self.assertFalse(self.apply())
        self.get_backend.assert_not_called()
        self.load_adapters.assert_not_called()
        self.assert_not_applied()

    def test_original_weights_are_used_without_the_adapter(self):
        with patch.object(model_adapter, "ADAPTER_DIRECTORY", self.folder / "absent"):
            self.assertFalse(self.apply())
        self.get_backend.assert_not_called()
        self.assert_not_applied()

    def test_compatible_base_requires_qwen_backend(self):
        self.get_backend.return_value = None
        with self.assertRaisesRegex(ValueError, "Qwen backend"):
            self.apply()
        self.load_adapters.assert_not_called()

    def test_missing_compatible_bundle_is_an_error(self):
        for name, content in self.files.items():
            with self.subTest(name=name):
                path = self.bundle / name
                path.unlink()
                try:
                    with self.assertRaises(FileNotFoundError):
                        self.apply()
                finally:
                    path.write_bytes(content)
        self.load_adapters.assert_not_called()
        self.assert_not_applied()

    def test_corrupt_weight_or_config_fails_before_loading(self):
        for name, content in self.files.items():
            with self.subTest(name=name):
                path = self.bundle / name
                path.write_bytes(content + b"tampered")
                try:
                    with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                        self.apply()
                finally:
                    path.write_bytes(content)
        self.load_adapters.assert_not_called()
        self.assert_not_applied()

    def test_requires_exact_sixteen_projection_paths(self):
        for defect in ("missing", "extra", "wrong_layer"):
            with self.subTest(defect=defect):
                self.layers = valid_layers()
                first = "model.layers.20.self_attn.q_proj"
                if defect == "missing":
                    del self.layers[first]
                elif defect == "extra":
                    self.layers["model.layers.19.self_attn.q_proj"] = FakeLoRALinear(2048)
                else:
                    self.layers["model.layers.19.self_attn.q_proj"] = self.layers.pop(first)
                with self.assertRaisesRegex(ValueError, "layer layout mismatch"):
                    self.apply()
                self.assert_not_applied()

    def test_wrong_rank_projection_dimension_or_scale_is_rejected(self):
        defects = (
            ("q_proj", "lora_a", (2048, 16)),
            ("q_proj", "lora_a", (1024, 8)),
            ("q_proj", "lora_b", (16, 2048)),
            ("q_proj", "lora_b", (8, 1024)),
            ("v_proj", "lora_b", (8, 2048)),
            ("v_proj", "scale", 2.5),
        )
        for projection, field, value in defects:
            with self.subTest(projection=projection, field=field, value=value):
                self.layers = valid_layers()
                layer = self.layers[f"model.layers.27.self_attn.{projection}"]
                setattr(layer, field, value if field == "scale" else SimpleNamespace(shape=value))
                with self.assertRaisesRegex(ValueError, "shape or scale mismatch"):
                    self.apply()
                self.assert_not_applied()

    def test_loader_error_is_propagated_without_success_marker(self):
        self.load_adapters.side_effect = RuntimeError("cannot attach")
        with self.assertRaisesRegex(RuntimeError, "cannot attach"):
            self.apply()
        self.assert_not_applied()


if __name__ == "__main__":
    unittest.main()
