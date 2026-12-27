import type TrackPlayerType from 'react-native-track-player';

type TrackPlayerModule = typeof TrackPlayerType;

let cachedModule: TrackPlayerModule | null | undefined;
let serviceRegistered = false;
let playerReady = false;

/**
 * Safely resolve react-native-track-player when linked in a native dev-client build.
 * Returns null in Expo Go / Web where the native module is absent.
 */
export function getTrackPlayer(): TrackPlayerModule | null {
  if (cachedModule !== undefined) {
    return cachedModule;
  }
  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const mod = require('react-native-track-player') as { default?: TrackPlayerModule };
    const resolved = mod?.default ?? (mod as unknown as TrackPlayerModule);
    cachedModule = typeof resolved?.setupPlayer === 'function' ? resolved : null;
  } catch {
    cachedModule = null;
  }
  return cachedModule;
}

export function registerPlaybackService(): void {
  if (serviceRegistered) return;
  const TP = getTrackPlayer();
  if (!TP) return;
  serviceRegistered = true;

  try {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { Event } = require('react-native-track-player') as typeof import('react-native-track-player');
    TP.registerPlaybackService(() => async () => {
      TP.addEventListener(Event.RemotePlay, () => {
        void TP.play();
      });
      TP.addEventListener(Event.RemotePause, () => {
        void TP.pause();
      });
      TP.addEventListener(Event.RemoteStop, () => {
        void TP.stop();
      });
      TP.addEventListener(Event.RemoteSeek, (event: { position: number }) => {
        void TP.seekTo(event.position);
      });
      TP.addEventListener(Event.RemoteJumpForward, async () => {
        const progress = await TP.getProgress();
        await TP.seekTo(progress.position + 30);
      });
      TP.addEventListener(Event.RemoteJumpBackward, async () => {
        const progress = await TP.getProgress();
        await TP.seekTo(Math.max(0, progress.position - 15));
      });
    });
  } catch {
    // Ignore on unlinked runtimes
  }
}

export async function ensurePlayerReady(): Promise<boolean> {
  if (playerReady) return true;
  const TP = getTrackPlayer();
  if (!TP) return false;
  try {
    await TP.setupPlayer({ autoHandleInterruptions: true });
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { Capability } = require('react-native-track-player') as typeof import('react-native-track-player');
    await TP.updateOptions({
      capabilities: [
        Capability.Play,
        Capability.Pause,
        Capability.SeekTo,
        Capability.JumpForward,
        Capability.JumpBackward,
      ],
      compactCapabilities: [Capability.Play, Capability.Pause, Capability.JumpBackward],
      forwardJumpInterval: 30,
      backwardJumpInterval: 15,
      progressUpdateEventInterval: 0.2,
    });
    playerReady = true;
    return true;
  } catch {
    return false;
  }
}
