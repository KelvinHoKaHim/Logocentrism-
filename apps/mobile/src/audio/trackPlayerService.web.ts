export interface TrackItem {
  id: string;
  url: string;
  title?: string;
  artist?: string;
  album?: string;
}

const SILENT_WAV_DATA_URI =
  'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';

export interface WebTrackPlayerAdapter {
  setupPlayer: (options?: Record<string, unknown>) => Promise<void>;
  updateOptions: (options?: Record<string, unknown>) => Promise<void>;
  reset: () => Promise<void>;
  add: (track: TrackItem | TrackItem[]) => Promise<void>;
  play: () => Promise<void>;
  pause: () => Promise<void>;
  stop: () => Promise<void>;
  seekTo: (seconds: number) => Promise<void>;
  setRate: (rate: number) => Promise<void>;
  unlock?: () => void;
  getProgress: () => Promise<{
    position: number;
    duration: number;
    buffered: number;
    ended?: boolean;
    paused?: boolean;
  }>;
}

let audioEl: HTMLAudioElement | null = null;
let cachedAdapter: WebTrackPlayerAdapter | null = null;

function ensureAudioElement(): HTMLAudioElement | null {
  if (typeof window === 'undefined' || typeof window.Audio === 'undefined') {
    return null;
  }
  if (!audioEl) {
    audioEl = new window.Audio();
    audioEl.preload = 'auto';
    audioEl.setAttribute('playsinline', 'true');
  }
  return audioEl;
}

export function getTrackPlayer(): WebTrackPlayerAdapter | null {
  const el = ensureAudioElement();
  if (!el) return null;
  if (!cachedAdapter) {
    cachedAdapter = {
      async setupPlayer() {
        ensureAudioElement();
      },
      async updateOptions() {
        // No-op on web HTMLAudioElement
      },
      unlock() {
        const audio = ensureAudioElement();
        if (!audio) return;
        if (!audio.paused && audio.currentSrc && audio.currentSrc !== SILENT_WAV_DATA_URI) {
          return;
        }
        try {
          audio.src = SILENT_WAV_DATA_URI;
          audio.volume = 0;
          const p = audio.play();
          if (p && typeof p.then === 'function') {
            void p
              .then(() => {
                if (audio.currentSrc === SILENT_WAV_DATA_URI || audio.src === SILENT_WAV_DATA_URI) {
                  audio.pause();
                  audio.volume = 1;
                }
              })
              .catch(() => {
                audio.volume = 1;
              });
          }
        } catch {
          audio.volume = 1;
        }
      },
      async reset() {
        const audio = ensureAudioElement();
        if (!audio) return;
        audio.pause();
        audio.removeAttribute('src');
        audio.load();
      },
      async add(track) {
        const audio = ensureAudioElement();
        if (!audio) return;
        const item = Array.isArray(track) ? track[0] : track;
        if (!item?.url) return;
        audio.volume = 1;
        audio.src = item.url;
        audio.load();
      },
      async play() {
        const audio = ensureAudioElement();
        if (!audio) return;
        audio.volume = 1;
        await audio.play();
      },
      async pause() {
        const audio = ensureAudioElement();
        audio?.pause();
      },
      async stop() {
        const audio = ensureAudioElement();
        if (!audio) return;
        audio.pause();
        audio.currentTime = 0;
      },
      async seekTo(seconds: number) {
        const audio = ensureAudioElement();
        if (!audio) return;
        audio.currentTime = Math.max(0, seconds);
      },
      async setRate(rate: number) {
        const audio = ensureAudioElement();
        if (!audio) return;
        audio.playbackRate = rate;
      },
      async getProgress() {
        const audio = ensureAudioElement();
        if (!audio) {
          return { position: 0, duration: 0, buffered: 0, ended: false, paused: true };
        }
        return {
          position: Number.isFinite(audio.currentTime) ? audio.currentTime : 0,
          duration: Number.isFinite(audio.duration) ? audio.duration : 0,
          buffered: 0,
          ended: audio.ended,
          paused: audio.paused,
        };
      },
    };
  }
  return cachedAdapter;
}

export function registerPlaybackService(): void {
  // Web playback relies on HTMLAudioElement inside the tab context.
}

export async function ensurePlayerReady(): Promise<boolean> {
  return ensureAudioElement() !== null;
}
