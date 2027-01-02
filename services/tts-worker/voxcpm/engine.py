"""Nano-vLLM-VoxCPM 2 inference adapter used by the unpublished VoxCPM worker."""

from __future__ import annotations

import asyncio
import inspect
import io
import logging
import os
import queue
import shutil
import threading
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from pathlib import Path
from typing import Any, TypeVar

import numpy as np
import soundfile as sf

logger = logging.getLogger(__name__)

ATTENTION_LORA_TARGETS = ["q_proj", "k_proj", "v_proj", "o_proj"]
DEFAULT_OUTPUT_SAMPLE_RATE = 48000

T = TypeVar("T")


def normalize_control_instruction(raw: str | None) -> str:
    """Strip wrapping parentheses from a VoxCPM style / voice-design prompt."""
    instruction = (raw or "").strip()
    if instruction.startswith("(") and instruction.endswith(")") and len(instruction) >= 2:
        instruction = instruction[1:-1].strip()
    return instruction


_YUE_LOCK_MARKERS = ("广东话", "廣東話", "粤语", "粵語", "cantonese")
_ZH_LOCK_MARKERS = ("普通话", "普通話", "国语", "國語", "mandarin")


def apply_lang_to_instruction(instruction: str, lang: str) -> str:
    """VoxCPM has no lang generate() argument; dialect must live in the control prefix."""
    locked = instruction.strip()
    normalized = (lang or "").strip().lower()
    lowered = locked.lower()
    if normalized == "yue":
        if any(marker in locked or marker in lowered for marker in _YUE_LOCK_MARKERS):
            return locked
        if locked:
            return f"广东话，{locked}"
        return "广东话"
    if normalized == "zh":
        if any(marker in locked or marker in lowered for marker in _ZH_LOCK_MARKERS):
            return locked
        if locked:
            return f"普通话，{locked}"
        return "普通话"
    return locked


def compose_target_text(
    spoken_text: str,
    *,
    style_prompt: str = "",
    voice_design_prompt: str | None = None,
    mode: str = "clone",
    lang: str = "",
) -> str:
    """Prefix spoken text with a parenthetical delivery instruction.

    VoxCPM 2 treats ``(instruction)sentence`` as a control prefix only in
    controllable cloning / voice design (``ref_audio_latents``, no prompt
    transcript). Hi-Fi cloning (``prompt_latents`` + ``prompt_text``) ignores
    the prefix and the model reads it as words to speak.
    """
    spoken = spoken_text.strip()
    if mode == "voice_design":
        instruction = normalize_control_instruction(voice_design_prompt or style_prompt)
    else:
        instruction = normalize_control_instruction(style_prompt)
    instruction = apply_lang_to_instruction(instruction, lang)
    if spoken.startswith("("):
        return spoken
    if instruction:
        return f"({instruction}){spoken}"
    return spoken


def prepare_lora_checkpoint_dir(adapter_path: Path) -> Path:
    """Map R2 `adapter.safetensors` onto the directory layout Nano-vLLM expects."""
    if adapter_path.is_dir():
        weights = adapter_path / "lora_weights.safetensors"
        if weights.is_file():
            return adapter_path
        adapter_file = adapter_path / "adapter.safetensors"
        if adapter_file.is_file():
            dest = adapter_path / "lora_weights.safetensors"
            shutil.copy2(adapter_file, dest)
            return adapter_path
        raise FileNotFoundError(f"LoRA directory has no weights: {adapter_path}")

    lora_dir = adapter_path.parent / f"{adapter_path.stem}_nanovllm"
    lora_dir.mkdir(parents=True, exist_ok=True)
    dest = lora_dir / "lora_weights.safetensors"
    if not dest.is_file() or dest.stat().st_mtime < adapter_path.stat().st_mtime:
        shutil.copy2(adapter_path, dest)
    config_src = adapter_path.parent / "lora_config.json"
    if config_src.is_file():
        shutil.copy2(config_src, lora_dir / "lora_config.json")
    return lora_dir


def float_pcm_to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    """Encode float PCM as 48 kHz (or native) 16-bit WAV bytes."""
    buf = io.BytesIO()
    pcm = np.asarray(audio, dtype=np.float32)
    if pcm.ndim > 1:
        pcm = np.mean(pcm, axis=-1)
    sf.write(buf, pcm, sample_rate, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def build_generate_kwargs(
    *,
    target_text: str,
    prompt_latents: bytes | None,
    prompt_text: str,
    ref_audio_latents: bytes | None,
    lora_name: str | None,
) -> dict[str, Any]:
    """Match Nano-vLLM-VoxCPM generate() rules from add_request().

    Prompt text is rejected when prompt latents are absent, and required when
    latents are present. Never send a stored transcript without latents.
    """
    kwargs: dict[str, Any] = {
        "target_text": target_text,
        "ref_audio_latents": ref_audio_latents,
        "lora_name": lora_name,
        "prompt_latents": None,
        "prompt_text": "",
    }
    if prompt_latents is None:
        return kwargs
    text = (prompt_text or "").strip()
    if not text:
        raise ValueError("Prompt text is required when prompt latents are provided")
    kwargs["prompt_latents"] = prompt_latents
    kwargs["prompt_text"] = text
    return kwargs


def resolve_model_source(base_dir: Path) -> str:
    """Prefer baked local weights; otherwise a HuggingFace repo id (runtime download)."""
    config = base_dir / "config.json"
    if config.is_file():
        return str(base_dir)
    hf_id = os.environ.get("VOXCPM_HF_MODEL", "openbmb/VoxCPM2").strip()
    if not hf_id:
        raise FileNotFoundError(
            f"VoxCPM 2 weights missing at {base_dir} (no config.json) and VOXCPM_HF_MODEL is empty. "
            "Bake weights with Dockerfile.voxcpm DOWNLOAD_VOXCPM_WEIGHTS=true "
            "(public openbmb/VoxCPM2, or VOXCPM_WEIGHTS_URL for a tarball), "
            "or set VOXCPM_HF_MODEL=openbmb/VoxCPM2 on a GPU host that can reach HuggingFace."
        )
    logger.warning(
        "No baked VoxCPM weights at %s; Nano-vLLM will resolve HuggingFace id %s at runtime.",
        base_dir,
        hf_id,
    )
    return hf_id


def has_running_event_loop() -> bool:
    """True when asyncio.get_running_loop() succeeds (RunPod sync handlers often do)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


def env_flag(name: str, *, default: bool) -> bool:
    """Parse a 1/true/yes/on vs 0/false/no/off environment flag."""
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def resolve_enforce_eager() -> bool:
    """Skip CUDA-graph capture so serverless init does not JIT LoRA Triton kernels.

    nano-vllm-voxcpm captures LoRA CUDA graphs whenever ``lora_config`` is set
    (``capture_lora_graphs = lora_config is not None``), even with no adapter
    loaded. This worker always builds ``LoRAConfig(enable_lm=True, enable_dit=True)``
    so voice_design jobs still enter ``capture_cudagraph``. During that capture,
    Triton's ``lora_shrink`` kernel asserts non-batch dims >= 16 for shapes
    ``[1, 1024]`` x ``[1024, 1]`` and the RunPod job fails before any WAV is
    written (a710128/nanovllm-voxcpm#63). ``VoxCPM.from_pretrained(enforce_eager=True)``
    skips capture; LoRA ``register_lora`` / generate still work in eager mode
    (fixed in nano-vllm-voxcpm 2.0.3). Default true so the published ``:voxcpm``
    image does not require a RunPod env override. Set ``VOXCPM_ENFORCE_EAGER=0``
    to re-enable graphs after an upstream Triton/graph fix.
    """
    return env_flag("VOXCPM_ENFORCE_EAGER", default=True)


def model_info_to_mapping(info: Any) -> Mapping[str, Any]:
    """Normalize Nano-vLLM get_model_info() dict / pydantic / dataclass returns."""
    if info is None:
        return {}
    if isinstance(info, Mapping):
        return info
    dump = getattr(info, "model_dump", None) or getattr(info, "dict", None)
    if callable(dump):
        dumped = dump()
        if isinstance(dumped, Mapping):
            return dumped
    out: dict[str, Any] = {}
    for key in ("output_sample_rate", "sample_rate", "encoder_sample_rate"):
        if hasattr(info, key):
            out[key] = getattr(info, key)
    return out


def sample_rate_from_model_info(info: Any, default: int = DEFAULT_OUTPUT_SAMPLE_RATE) -> int:
    mapping = model_info_to_mapping(info)
    raw = mapping.get("output_sample_rate") or mapping.get("sample_rate") or default
    return int(raw)


def materialize_server_result(result: Any) -> Any:
    """Resolve coroutines / async generators that SyncVoxCPM2 callers must not receive.

    Must run on a thread with no *running* asyncio loop. A dedicated inference
    thread satisfies that; the RunPod handler thread often does not.
    """
    if inspect.iscoroutine(result):
        return asyncio.run(result)
    if inspect.isasyncgen(result):
        async def _collect() -> list[Any]:
            return [item async for item in result]

        return asyncio.run(_collect())
    if inspect.isgenerator(result):
        return list(result)
    return result


class IsolatedInferenceThread:
    """Serialize VoxCPM calls onto a thread that never has a running asyncio loop.

    nano-vllm-voxcpm 2.0.5 `VoxCPM.from_pretrained` returns AsyncVoxCPM2ServerPool
    when `asyncio.get_running_loop()` succeeds, else SyncVoxCPM2ServerPool.
    RunPod's sync handler is invoked from the worker's running loop, so loading
    on that thread would yield an async pool whose generate() is an async
    generator. SyncVoxCPM2ServerPool.generate() uses loop.run_until_complete on
    a private loop, which also fails when any loop is already running in-thread.
    """

    def __init__(self, *, name: str = "voxcpm-infer") -> None:
        self._jobs: queue.Queue[tuple[Callable[[], Any], Future[Any]] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name=name, daemon=True)
        self._ready = threading.Event()
        self._thread.start()
        self._ready.wait()

    def _run(self) -> None:
        self._ready.set()
        while True:
            item = self._jobs.get()
            if item is None:
                return
            fn, fut = item
            try:
                fut.set_result(fn())
            except Exception as exc:  # noqa: BLE001 — marshal worker failures onto Future
                fut.set_exception(exc)

    def submit(self, fn: Callable[[], T]) -> T:
        fut: Future[T] = Future()
        self._jobs.put((fn, fut))
        return fut.result()


def create_pretrained_server(
    *,
    model_source: str,
    lora_config: Any,
    devices: list[int],
    enforce_eager: bool | None = None,
) -> Any:
    """Load Nano-vLLM VoxCPM. Must not run on a thread with a running asyncio loop."""
    if has_running_event_loop():
        raise RuntimeError(
            "VoxCPM.from_pretrained must not run on a thread with a running asyncio loop. "
            "nano-vllm-voxcpm 2.0.5 would return AsyncVoxCPM2ServerPool, and a sync "
            "RunPod handler cannot consume its coroutines / async generator."
        )
    from nanovllm_voxcpm import VoxCPM
    from nanovllm_voxcpm.models.voxcpm2.config import LoRAConfig

    del LoRAConfig  # imported to fail fast if the voxcpm2 extra is missing
    eager = resolve_enforce_eager() if enforce_eager is None else enforce_eager
    return VoxCPM.from_pretrained(
        model=model_source,
        devices=devices or [0],
        max_num_batched_tokens=int(os.environ.get("VOXCPM_MAX_BATCHED_TOKENS", "8192")),
        max_num_seqs=int(os.environ.get("VOXCPM_MAX_NUM_SEQS", "8")),
        max_model_len=int(os.environ.get("VOXCPM_MAX_MODEL_LEN", "4096")),
        gpu_memory_utilization=float(os.environ.get("VOXCPM_GPU_MEMORY_UTILIZATION", "0.85")),
        enforce_eager=eager,
        lora_config=lora_config,
    )


class NanoVllmVoxCPMEngine:
    """Production engine wrapping `nanovllm_voxcpm.VoxCPM`.

    Inference is isolated onto a dedicated thread so RunPod serverless (sync
    handler on an asyncio loop) still gets SyncVoxCPM2ServerPool semantics.
    Injected test servers default to in-thread calls unless isolate_inference=True.
    """

    def __init__(
        self,
        server: Any | None = None,
        *,
        isolate_inference: bool | None = None,
    ) -> None:
        self._server = server
        self._loaded_lora: str | None = None
        self.base_loads = 0
        self.lora_loads: list[str | None] = []
        self.sample_rate = DEFAULT_OUTPUT_SAMPLE_RATE
        self._isolate = isolate_inference if isolate_inference is not None else server is None
        self._thread: IsolatedInferenceThread | None = IsolatedInferenceThread() if self._isolate else None

    def _call(self, fn: Callable[[], T]) -> T:
        if self._thread is not None:
            return self._thread.submit(fn)
        return fn()

    def _invoke(self, method_name: str, *args: Any, **kwargs: Any) -> Any:
        def _do() -> Any:
            method = getattr(self._server, method_name)
            return materialize_server_result(method(*args, **kwargs))

        return self._call(_do)

    def _read_sample_rate(self) -> int:
        info_fn = getattr(self._server, "get_model_info", None)
        if not callable(info_fn):
            return self.sample_rate
        info = self._invoke("get_model_info")
        return sample_rate_from_model_info(info, self.sample_rate)

    def _wait_until_ready(self) -> None:
        ready = getattr(self._server, "wait_for_ready", None)
        if not callable(ready):
            return
        self._invoke("wait_for_ready")

    def load_base_weights(self, base_dir: Path) -> None:
        if self._server is not None:
            self.base_loads += 1
            try:
                self._wait_until_ready()
            except (AttributeError, TypeError, RuntimeError):
                logger.debug("Injected server has no wait_for_ready()", exc_info=True)
            try:
                self.sample_rate = self._read_sample_rate()
            except (AttributeError, TypeError, RuntimeError, KeyError):
                logger.debug("Injected server has no usable get_model_info()", exc_info=True)
            return

        try:
            from nanovllm_voxcpm.models.voxcpm2.config import LoRAConfig
        except ImportError as exc:
            raise RuntimeError(
                "nano-vllm-voxcpm is not installed in this image. Build services/tts-worker/"
                "Dockerfile.voxcpm (not the live GPT-SoVITS Dockerfile) on a CUDA host."
            ) from exc

        model_source = resolve_model_source(Path(base_dir))
        max_rank = int(os.environ.get("VOXCPM_LORA_RANK", "32"))
        lora_config = LoRAConfig(
            enable_lm=True,
            enable_dit=True,
            enable_proj=False,
            max_loras=int(os.environ.get("VOXCPM_MAX_LORAS", "1")),
            max_lora_rank=max_rank,
            target_modules_lm=ATTENTION_LORA_TARGETS,
            target_modules_dit=ATTENTION_LORA_TARGETS,
            target_proj_modules=[],
        )
        devices_raw = os.environ.get("VOXCPM_DEVICES", "0")
        devices = [int(part) for part in devices_raw.split(",") if part.strip().isdigit()]

        def _load() -> Any:
            return create_pretrained_server(
                model_source=model_source,
                lora_config=lora_config,
                devices=devices,
            )

        self._server = self._call(_load)
        self._wait_until_ready()
        self.sample_rate = self._read_sample_rate()
        self.base_loads += 1

    def load_lora(self, lora_path: Path | None) -> None:
        if lora_path is None:
            self.lora_loads.append(None)
            return
        if self._server is None:
            raise RuntimeError("load_base_weights must run before load_lora.")
        lora_dir = prepare_lora_checkpoint_dir(Path(lora_path))
        name = f"voice_{lora_dir.name}"
        if self._loaded_lora == name:
            self.lora_loads.append(Path(lora_path).name)
            return
        previous = self._loaded_lora
        if previous and hasattr(self._server, "unregister_lora"):
            try:
                self._invoke("unregister_lora", previous)
            except Exception:
                logger.exception("Failed to unregister previous LoRA %s", previous)
        self._invoke("register_lora", name, str(lora_dir))
        self._loaded_lora = name
        self.lora_loads.append(Path(lora_path).name)

    def synthesize_single_line(
        self,
        *,
        text: str,
        lang: str,
        style_prompt: str,
        ref_wav_path: Path | None,
        voice_design_prompt: str | None,
        mode: str,
        prompt_text: str = "",
    ) -> bytes:
        if self._server is None:
            raise RuntimeError("VoxCPM engine is not loaded; call load_base_weights first.")
        target = compose_target_text(
            text,
            style_prompt=style_prompt,
            voice_design_prompt=voice_design_prompt,
            mode=mode,
            lang=lang,
        )
        prompt_latents: bytes | None = None
        ref_latents: bytes | None = None
        stored_prompt = (prompt_text or "").strip()
        if ref_wav_path is not None and Path(ref_wav_path).is_file():
            wav_bytes = Path(ref_wav_path).read_bytes()
            wav_format = Path(ref_wav_path).suffix.lstrip(".") or "wav"
            encoded = self._invoke("encode_latents", wav_bytes, wav_format)
            ref_latents = encoded
            # Hi-Fi continuation (prompt_latents + prompt_text) disables style
            # control and causes the parenthetical to be spoken (OpenBMB/VoxCPM#210).
            if stored_prompt and not target.startswith("("):
                prompt_latents = encoded
            else:
                stored_prompt = ""
        else:
            stored_prompt = ""
        lora_name = self._loaded_lora if mode == "lora" else None
        generate_kwargs = build_generate_kwargs(
            target_text=target,
            prompt_latents=prompt_latents,
            prompt_text=stored_prompt,
            ref_audio_latents=ref_latents,
            lora_name=lora_name,
        )
        chunks = self._invoke("generate", **generate_kwargs)
        if inspect.isgenerator(chunks):
            chunks = list(chunks)
        if not chunks:
            raise RuntimeError("Nano-vLLM-VoxCPM generate() returned no audio chunks.")
        wav = np.concatenate(chunks, axis=0)
        return float_pcm_to_wav_bytes(wav, self.sample_rate)
