"""The pinned Qwen base, and an optional Korean vocabulary LoRA for it.

Releases do not include the LoRA. It is used where its files are present.
"""

import hashlib
from pathlib import Path

MODEL_ID = "mlx-community/Qwen3-ASR-1.7B-8bit"
BASE_REVISION = "a8379a2e2f9e313c9292cdf1af4055ab56d50d55"
BASE_CONFIG_SHA256 = "1b76b3b6c655fc54595da025f7a96474ad9fa86363303fbdd61a7d8483ccfaf7"
ADAPTER_VERSION = "korean-vocabulary-v9"
ADAPTER_DIRECTORY = Path(__file__).with_name("adapters") / ADAPTER_VERSION
ADAPTER_SHA256 = "0e2a820086897eeeca275827aabf72c41a583ef3c66d5a074f3eeff4a887f3e6"
ADAPTER_CONFIG_SHA256 = "1df79e14103713a4b6e6967eb9a5b0fe41914d799402e36c774f797b14b1fd4b"


def revision_options(model_id: str) -> dict:
    """Keep the default model on the base revision used to train the adapter."""
    return {"revision": BASE_REVISION} if model_id == MODEL_ID else {}


def apply_selected_adapter(model, model_path: str) -> bool:
    """Attach v9 to its compatible base before warm-up or transcription.

    Without the adapter, and for other model configurations, the original
    weights are used. Incomplete or corrupt adapter files are load errors, not
    silent fallbacks.
    """
    if not ADAPTER_DIRECTORY.is_dir():
        return False
    config_path = Path(model_path) / "config.json"
    if not config_path.is_file():
        return False
    if hashlib.sha256(config_path.read_bytes()).hexdigest() != BASE_CONFIG_SHA256:
        return False

    from vvrite.qwen_inference import _qwen_backend

    backend = _qwen_backend(model)
    if backend is None:
        raise ValueError("The selected vocabulary adapter requires the Qwen backend")
    if getattr(backend, "_vvrite_adapter_version", None) == ADAPTER_VERSION:
        return True

    for filename, expected in (
        ("adapters.safetensors", ADAPTER_SHA256),
        ("adapter_config.json", ADAPTER_CONFIG_SHA256),
    ):
        if hashlib.sha256((ADAPTER_DIRECTORY / filename).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Bundled vocabulary adapter checksum mismatch: {filename}")

    from mlx_lm.tuner.lora import LoRALinear
    from mlx_lm.tuner.utils import load_adapters

    load_adapters(backend, str(ADAPTER_DIRECTORY))
    expected_layers = {
        f"model.layers.{index}.self_attn.{projection}": (2048, output)
        for index in range(20, 28)
        for projection, output in (("q_proj", 2048), ("v_proj", 1024))
    }
    layers = {name: layer for name, layer in backend.named_modules()
              if isinstance(layer, LoRALinear)}
    if set(layers) != set(expected_layers):
        raise ValueError("Vocabulary adapter layer layout mismatch")
    for name, layer in layers.items():
        inputs, outputs = expected_layers[name]
        if (layer.lora_a.shape != (inputs, 8)
                or layer.lora_b.shape != (8, outputs)
                or layer.scale != 20.0):
            raise ValueError(f"Vocabulary adapter shape or scale mismatch: {name}")
    backend.eval()
    backend._vvrite_adapter_version = ADAPTER_VERSION
    return True
