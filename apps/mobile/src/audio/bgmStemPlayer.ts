import { createAudioPlayer, setAudioModeAsync, type AudioPlayer } from 'expo-audio';
import { Platform } from 'react-native';

let webBgmEl: HTMLAudioElement | null = null;
let nativeBgm: AudioPlayer | null = null;
let bgmUrl: string | null = null;
let volume = 0.35;
let muted = false;

function effectiveVolume(): number {
  return muted ? 0 : Math.max(0, Math.min(1, volume));
}

function applyVolume(): void {
  const v = effectiveVolume();
  if (Platform.OS === 'web' && webBgmEl) {
    webBgmEl.volume = v;
  }
  if (nativeBgm) {
    nativeBgm.volume = v;
  }
}

function ensureWebBgm(): HTMLAudioElement | null {
  if (Platform.OS !== 'web' || typeof window === 'undefined' || typeof window.Audio === 'undefined') {
    return null;
  }
  if (!webBgmEl) {
    webBgmEl = new window.Audio();
    webBgmEl.loop = true;
    webBgmEl.preload = 'auto';
    webBgmEl.setAttribute('playsinline', 'true');
  }
  return webBgmEl;
}

export function getBgmVolume(): number {
  return volume;
}

export function isBgmMuted(): boolean {
  return muted;
}

export function setBgmVolume(next: number): void {
  volume = Math.max(0, Math.min(1, next));
  applyVolume();
}

export function setBgmMuted(next: boolean): void {
  muted = next;
  applyVolume();
}

export async function loadBgmStem(url: string | null): Promise<void> {
  await stopBgmStem();
  bgmUrl = url && url.length > 0 ? url : null;
  if (!bgmUrl) return;
  if (Platform.OS === 'web') {
    const el = ensureWebBgm();
    if (!el) return;
    el.loop = true;
    el.src = bgmUrl;
    el.load();
    applyVolume();
    return;
  }
  await setAudioModeAsync({ playsInSilentMode: true }).catch(() => undefined);
  nativeBgm = createAudioPlayer(bgmUrl);
  (nativeBgm as AudioPlayer & { loop?: boolean }).loop = true;
  applyVolume();
}

export async function playBgmStem(): Promise<void> {
  if (!bgmUrl) return;
  applyVolume();
  if (Platform.OS === 'web') {
    const el = ensureWebBgm();
    if (!el) return;
    try {
      await el.play();
    } catch {
      // Autoplay may be blocked until a later user gesture.
    }
    return;
  }
  nativeBgm?.play();
}

export async function pauseBgmStem(): Promise<void> {
  if (Platform.OS === 'web') {
    webBgmEl?.pause();
    return;
  }
  nativeBgm?.pause();
}

export async function seekBgmStem(ms: number): Promise<void> {
  const seconds = Math.max(0, ms / 1000);
  if (Platform.OS === 'web' && webBgmEl) {
    try {
      webBgmEl.currentTime = seconds;
    } catch {
      // Ignore until metadata is ready
    }
    return;
  }
  const native = nativeBgm as (AudioPlayer & { seekTo?: (seconds: number) => void }) | null;
  if (native?.seekTo) {
    native.seekTo(seconds);
  }
}

export async function stopBgmStem(): Promise<void> {
  if (Platform.OS === 'web' && webBgmEl) {
    try {
      webBgmEl.pause();
      webBgmEl.removeAttribute('src');
      webBgmEl.load();
    } catch {
      // Ignore unload errors
    }
  }
  if (nativeBgm) {
    try {
      nativeBgm.pause();
      nativeBgm.remove();
    } catch {
      // Ignore cleanup errors
    }
    nativeBgm = null;
  }
  bgmUrl = null;
}
