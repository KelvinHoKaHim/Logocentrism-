"""TTS provider package exports."""

from app.services.tts.base import (
    CachedClipResult,
    EmotionClipConfig,
    TTSProvider,
    VoiceConfig,
    compute_clip_hash,
)
from app.services.tts.doubao_seed import DoubaoDisabledError, DoubaoTTSProvider
from app.services.tts.edge_provider import EdgeTTSProvider
from app.services.tts.language_route import LanguageRoutedTTSProvider
from app.services.tts.mock_provider import MockTTSProvider
from app.services.tts.runpod_gptsovits import RunPodGPTSoVITSProvider
from app.services.tts.runpod_voxcpm import RunPodDispatchError, RunPodVoxCPMProvider

__all__ = [
    "CachedClipResult",
    "DoubaoDisabledError",
    "DoubaoTTSProvider",
    "EdgeTTSProvider",
    "EmotionClipConfig",
    "LanguageRoutedTTSProvider",
    "MockTTSProvider",
    "RunPodDispatchError",
    "RunPodGPTSoVITSProvider",
    "RunPodVoxCPMProvider",
    "TTSProvider",
    "VoiceConfig",
    "compute_clip_hash",
]
