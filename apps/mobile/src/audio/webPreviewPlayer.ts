import { createAudioPlayer, setAudioModeAsync, type AudioPlayer } from 'expo-audio';
import { Platform } from 'react-native';

// Tiny silent PCM WAV data URI used synchronously inside a tap gesture to unlock iOS Safari audio.
const SILENT_WAV_DATA_URI =
  'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';

let webAudioEl: HTMLAudioElement | null = null;
let nativePlayer: AudioPlayer | null = null;
let nativeSub: { remove?: () => void } | null = null;

function ensureWebAudio(): HTMLAudioElement | null {
  if (Platform.OS !== 'web' || typeof window === 'undefined' || typeof window.Audio === 'undefined') {
    return null;
  }
  if (!webAudioEl) {
    webAudioEl = new window.Audio();
    webAudioEl.preload = 'auto';
    webAudioEl.setAttribute('playsinline', 'true');
  }
  return webAudioEl;
}

/**
 * Prime the persistent web HTMLAudioElement synchronously during a user tap gesture
 * before any async fetch (e.g. POST /v1/voices/{id}/preview), so iOS Safari WebKit
 * allows subsequent playback of the returned presigned audio URL.
 */
export function unlockPreviewAudio(): void {
  const el = ensureWebAudio();
  if (!el) return;
  if (!el.paused && el.currentSrc && el.currentSrc !== SILENT_WAV_DATA_URI) {
    return;
  }
  try {
    el.src = SILENT_WAV_DATA_URI;
    el.volume = 0;
    const p = el.play();
    if (p && typeof p.then === 'function') {
      void p
        .then(() => {
          if (el.currentSrc === SILENT_WAV_DATA_URI || el.src === SILENT_WAV_DATA_URI) {
            el.pause();
            el.volume = 1;
          }
        })
        .catch(() => {
          el.volume = 1;
        });
    }
  } catch {
    el.volume = 1;
  }
}

export function stopPreviewAudio(): void {
  if (Platform.OS === 'web') {
    const el = ensureWebAudio();
    if (el) {
      el.onended = null;
      el.onerror = null;
      try {
        el.pause();
        el.currentTime = 0;
      } catch {
        // Ignore pause/reset errors on unloaded audio
      }
    }
    return;
  }
  if (nativeSub?.remove) {
    try {
      nativeSub.remove();
    } catch {
      // Ignore cleanup errors
    }
    nativeSub = null;
  }
  if (nativePlayer) {
    try {
      nativePlayer.pause();
      nativePlayer.remove();
    } catch {
      // Ignore cleanup errors
    }
    nativePlayer = null;
  }
}

export async function playPreviewUrl(url: string, onDone?: () => void): Promise<void> {
  stopPreviewAudio();
  if (Platform.OS === 'web') {
    const el = ensureWebAudio();
    if (!el) {
      onDone?.();
      return;
    }
    el.volume = 1;
    el.onended = () => {
      onDone?.();
    };
    el.onerror = () => {
      onDone?.();
    };
    el.src = url;
    el.load();
    await el.play();
    return;
  }

  await setAudioModeAsync({ playsInSilentMode: true }).catch(() => undefined);
  const player = createAudioPlayer(url);
  nativePlayer = player;
  player.volume = 1;
  if (onDone && typeof player.addListener === 'function') {
    nativeSub = player.addListener('playbackStatusUpdate', (status: { didJustFinish?: boolean }) => {
      if (status?.didJustFinish) {
        onDone();
      }
    });
  }
  player.play();
}
