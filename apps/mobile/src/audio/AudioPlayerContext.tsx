import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { AppState, Platform } from 'react-native';

import { apiClient } from '@/api/client';
import { EMPTY_SYNC_MANIFEST } from '@/api/demoData';
import type { BookResponse, ChapterSyncManifest } from '@/api/generated';
import { useListeningProgress } from '@/audio/ListeningProgressProvider';
import {
  loadBgmStem,
  pauseBgmStem,
  playBgmStem,
  seekBgmStem,
  setBgmMuted as applyBgmMuted,
  setBgmVolume as applyBgmVolume,
  stopBgmStem,
} from '@/audio/bgmStemPlayer';
import {
  advanceAfterChapterEnd,
  selectChapterWithoutAutoplay,
  skipToAdjacentChapter,
  type ChapterLoadResult,
} from '@/audio/chapterPlayback';
import { ensurePlayerReady, getTrackPlayer } from '@/audio/trackPlayerService';
import {
  canSkipToNextChapter,
  canSkipToPreviousChapter,
  UNRENDERED_CHAPTER_ERROR,
} from '@/utils/chapterSelect';
import {
  chapterResumeStartMs,
  isChapterFullyRead,
} from '@/utils/listeningProgress';
import { findActiveLineIndex } from '@/utils/syncSearch';

export type LoadChapterOptions = {
  startMs?: number;
  autoplay?: boolean;
  resume?: boolean;
};

export type SleepTimerMinutes = null | 15 | 30 | 60;

interface AudioPlayerContextValue {
  activeBook: BookResponse | null;
  activeChapterIndex: number;
  activeChapterId: string | null;
  manifest: ChapterSyncManifest;
  activeLineIndex: number;
  isPlaying: boolean;
  positionMs: number;
  durationMs: number;
  playbackRate: number;
  sleepTimerMinutes: SleepTimerMinutes;
  chapterLoading: boolean;
  playbackError: string | null;
  canSkipPreviousChapter: boolean;
  canSkipNextChapter: boolean;
  loadChapter: (
    book: BookResponse,
    chapterIndex: number,
    options?: LoadChapterOptions,
  ) => Promise<void>;
  unloadBook: (bookId?: string) => Promise<void>;
  refreshManifest: (manifest: ChapterSyncManifest, audioUrl?: string) => Promise<void>;
  togglePlayPause: () => Promise<void>;
  seekToMs: (ms: number) => Promise<void>;
  skipByMs: (deltaMs: number) => Promise<void>;
  skipToPreviousChapter: () => Promise<void>;
  skipToNextChapter: () => Promise<void>;
  setPlaybackRate: (rate: number) => Promise<void>;
  setSleepTimer: (minutes: SleepTimerMinutes) => void;
  bgmVolume: number;
  bgmMuted: boolean;
  hasBgmStem: boolean;
  setBgmVolume: (volume: number) => void;
  setBgmMuted: (muted: boolean) => void;
}

const AudioPlayerContext = createContext<AudioPlayerContextValue | null>(null);

export function AudioPlayerProvider({ children }: { children: React.ReactNode }) {
  const [activeBook, setActiveBook] = useState<BookResponse | null>(null);
  const [activeChapterIndex, setActiveChapterIndex] = useState<number>(0);
  const [activeChapterId, setActiveChapterId] = useState<string | null>(null);
  const [manifest, setManifest] = useState<ChapterSyncManifest>(EMPTY_SYNC_MANIFEST);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [positionMs, setPositionMs] = useState<number>(0);
  const [playbackRate, setPlaybackRateState] = useState<number>(1.0);
  const [sleepTimerMinutes, setSleepTimerMinutes] = useState<SleepTimerMinutes>(null);
  const [bgmVolume, setBgmVolumeState] = useState<number>(0.35);
  const [bgmMuted, setBgmMutedState] = useState<boolean>(false);
  const [hasBgmStem, setHasBgmStem] = useState<boolean>(false);
  const [chapterLoading, setChapterLoading] = useState<boolean>(false);
  const [playbackError, setPlaybackError] = useState<string | null>(null);
  const nativeActiveRef = useRef<boolean>(false);
  const activeBookRef = useRef<BookResponse | null>(null);
  const activeChapterIndexRef = useRef<number>(0);
  const activeChapterIdRef = useRef<string | null>(null);
  const isPlayingRef = useRef<boolean>(false);
  const chapterLoadingRef = useRef<boolean>(false);
  const sleepPausedRef = useRef<boolean>(false);
  const handlingChapterEndRef = useRef<boolean>(false);
  const playbackEpochRef = useRef<number>(0);
  const positionMsRef = useRef<number>(0);
  const durationMsRef = useRef<number>(0);
  const lastSavedAtRef = useRef<number>(0);
  const { getChapterProgress, saveProgress, ensureReady } = useListeningProgress();
  const getChapterProgressRef = useRef(getChapterProgress);
  const saveProgressRef = useRef(saveProgress);
  const ensureReadyRef = useRef(ensureReady);
  getChapterProgressRef.current = getChapterProgress;
  saveProgressRef.current = saveProgress;
  ensureReadyRef.current = ensureReady;

  const durationMs = manifest.duration_ms || 0;
  durationMsRef.current = durationMs;
  const activeLineIndex = useMemo(
    () => findActiveLineIndex(manifest.lines, positionMs),
    [manifest.lines, positionMs],
  );
  const canSkipPreviousChapter = canSkipToPreviousChapter(activeBook?.chapters, activeChapterIndex);
  const canSkipNextChapter = canSkipToNextChapter(activeBook?.chapters, activeChapterIndex);

  const setPlaying = useCallback((next: boolean) => {
    isPlayingRef.current = next;
    setIsPlaying(next);
  }, []);

  const bumpPlaybackEpoch = useCallback(() => {
    playbackEpochRef.current += 1;
    return playbackEpochRef.current;
  }, []);

  const startPlayback = useCallback(async () => {
    const TP = getTrackPlayer();
    if (!TP || !nativeActiveRef.current) {
      setPlaying(false);
      return;
    }
    sleepPausedRef.current = false;
    setPlaying(true);
    try {
      await TP.play();
    } catch {
      setPlaying(false);
      setPlaybackError('Could not start audio playback.');
      return;
    }
    await playBgmStem();
    await seekBgmStem(positionMsRef.current);
  }, [setPlaying]);

  const persistListeningProgress = useCallback(
    async (force = false) => {
      const book = activeBookRef.current;
      const chapterId = activeChapterIdRef.current;
      if (!book || !chapterId) return;
      if (chapterLoadingRef.current) return;
      const now = Date.now();
      if (!force && now - lastSavedAtRef.current < 2000) return;
      lastSavedAtRef.current = now;
      const duration = durationMsRef.current;
      const position = positionMsRef.current;
      const completed = isChapterFullyRead(
        {
          completed: false,
          furthest_ms: position,
          duration_ms: duration,
        },
        duration,
      );
      await saveProgressRef.current({
        book_id: book.id,
        chapter_id: chapterId,
        chapter_index: activeChapterIndexRef.current,
        position_ms: position,
        furthest_ms: position,
        duration_ms: duration,
        completed,
      });
    },
    [],
  );

  const seekLoadedChapter = useCallback(async (startMs: number) => {
    const clamped = Math.max(0, Math.round(startMs));
    setPositionMs(clamped);
    positionMsRef.current = clamped;
    if (clamped <= 0) return;
    const TP = getTrackPlayer();
    if (TP && nativeActiveRef.current) {
      try {
        await TP.seekTo(clamped / 1000);
      } catch {
        // Seek can fail before the media element has metadata; retry shortly.
      }
      try {
        await new Promise((resolve) => setTimeout(resolve, 120));
        await TP.seekTo(clamped / 1000);
      } catch {
        // Keep the UI position even if the second seek fails.
      }
    }
    await seekBgmStem(clamped);
  }, []);

  const loadChapterInternal = useCallback(
    async (
      book: BookResponse,
      chapterIndex: number,
      startMs = 0,
    ): Promise<ChapterLoadResult> => {
      const ch =
        book.chapters?.find((chapter) => chapter.chapter_index === chapterIndex) ??
        book.chapters?.[0];
      await persistListeningProgress(true);
      bumpPlaybackEpoch();
      setPlaying(false);
      setChapterLoading(true);
      chapterLoadingRef.current = true;
      const resumeMs = Math.max(0, Math.round(startMs));
      setActiveBook(book);
      activeBookRef.current = book;
      setActiveChapterIndex(ch?.chapter_index ?? chapterIndex);
      activeChapterIndexRef.current = ch?.chapter_index ?? chapterIndex;
      setActiveChapterId(ch?.id ?? null);
      activeChapterIdRef.current = ch?.id ?? null;
      setPositionMs(resumeMs);
      positionMsRef.current = resumeMs;
      setPlaybackError(null);
      nativeActiveRef.current = false;

      try {
        if (!ch) {
          const error = 'This book has no playable chapter.';
          setManifest(EMPTY_SYNC_MANIFEST);
          setHasBgmStem(false);
          setPlaybackError(error);
          await stopBgmStem();
          return { ok: false, error };
        }
        if (ch.status !== 'ready') {
          setManifest(EMPTY_SYNC_MANIFEST);
          setHasBgmStem(false);
          setPlaybackError(UNRENDERED_CHAPTER_ERROR);
          const TP = getTrackPlayer();
          if (TP) {
            try {
              await TP.reset();
            } catch {
              // Player may already be idle.
            }
          }
          await stopBgmStem();
          return { ok: false, error: UNRENDERED_CHAPTER_ERROR };
        }

        try {
          const pb = await apiClient.getChapterPlayback(book.id, ch.id);
          if (pb.sync_manifest) {
            setManifest(pb.sync_manifest);
          }
          const bgmUrl = pb.bgm_audio_url ?? null;
          setHasBgmStem(Boolean(bgmUrl));
          await loadBgmStem(bgmUrl);
          if (!pb.audio_url) {
            throw new Error('Chapter audio is not available.');
          }
          const ready = await ensurePlayerReady();
          const TP = getTrackPlayer();
          if (!ready || !TP) {
            throw new Error('Audio player is not ready.');
          }
          await TP.reset();
          await TP.add({
            id: ch.id,
            url: pb.audio_url,
            title: ch.title,
            artist: book.author ?? 'Audiobook Studio',
            album: book.title,
          });
          nativeActiveRef.current = true;
          if (startMs > 0) {
            await seekLoadedChapter(startMs);
          }
          return { ok: true };
        } catch (err) {
          nativeActiveRef.current = false;
          setHasBgmStem(false);
          const error = err instanceof Error ? err.message : 'Could not load chapter audio.';
          setPlaybackError(error);
          return { ok: false, error };
        }
      } finally {
        setChapterLoading(false);
        chapterLoadingRef.current = false;
      }
    },
    [bumpPlaybackEpoch, persistListeningProgress, seekLoadedChapter, setPlaying],
  );

  const resolveStartMs = useCallback(
    (book: BookResponse, chapterIndex: number, options?: LoadChapterOptions) => {
      if (typeof options?.startMs === 'number') {
        return Math.max(0, options.startMs);
      }
      if (!options?.resume) return 0;
      const chapter =
        book.chapters?.find((item) => item.chapter_index === chapterIndex) ?? book.chapters?.[0];
      if (!chapter) return 0;
      return chapterResumeStartMs(
        getChapterProgressRef.current(book.id, chapter.id),
        chapter.duration_ms,
      );
    },
    [],
  );

  const loadChapter = useCallback(
    async (book: BookResponse, chapterIndex: number, options?: LoadChapterOptions) => {
      sleepPausedRef.current = false;
      if (options?.resume) {
        await ensureReadyRef.current();
      }
      const startMs = resolveStartMs(book, chapterIndex, options);
      const loaded = await selectChapterWithoutAutoplay({
        chapterIndex,
        loadChapter: (nextIndex) => loadChapterInternal(book, nextIndex, startMs),
      });
      if (loaded.ok && options?.autoplay) {
        await startPlayback();
      }
    },
    [loadChapterInternal, resolveStartMs, startPlayback],
  );

  const handleChapterEnded = useCallback(async () => {
    if (handlingChapterEndRef.current) return;
    handlingChapterEndRef.current = true;
    const book = activeBookRef.current;
    const chapterIndex = activeChapterIndexRef.current;
    const stillPlaying = isPlayingRef.current;
    const sleepPaused = sleepPausedRef.current;
    setPlaying(false);
    await pauseBgmStem();
    const duration = durationMsRef.current;
    if (duration > 0) {
      setPositionMs(duration);
      positionMsRef.current = duration;
    }
    await persistListeningProgress(true);
    try {
      if (!book) return;
      await ensureReadyRef.current();
      await advanceAfterChapterEnd({
        chapters: book.chapters,
        currentChapterIndex: chapterIndex,
        sleepPaused,
        stillPlaying,
        loadChapter: (nextIndex) =>
          loadChapterInternal(
            book,
            nextIndex,
            resolveStartMs(book, nextIndex, { resume: true }),
          ),
        startPlayback: async () => {
          if (sleepPausedRef.current) return;
          await startPlayback();
        },
      });
    } finally {
      handlingChapterEndRef.current = false;
    }
  }, [loadChapterInternal, persistListeningProgress, resolveStartMs, setPlaying, startPlayback]);

  const handleChapterEndedRef = useRef(handleChapterEnded);
  useEffect(() => {
    handleChapterEndedRef.current = handleChapterEnded;
  }, [handleChapterEnded]);

  // 200ms progress polling cadence matching useProgress(0.2)
  useEffect(() => {
    if (!isPlaying) return;
    const interval = setInterval(async () => {
      const TP = getTrackPlayer();
      if (TP && nativeActiveRef.current) {
        try {
          const p = (await TP.getProgress()) as {
            position: number;
            duration: number;
            buffered: number;
            ended?: boolean;
            paused?: boolean;
          };
          if (p.ended || (p.duration > 0 && p.position >= p.duration - 0.05 && p.paused)) {
            const endMs = Math.round(p.duration * 1000);
            setPositionMs(endMs);
            positionMsRef.current = endMs;
            await handleChapterEndedRef.current();
            return;
          }
          const nextMs = Math.round(p.position * 1000);
          setPositionMs(nextMs);
          positionMsRef.current = nextMs;
          void persistListeningProgress(false);
          return;
        } catch {
          // Keep the last known position if the player cannot report progress.
        }
      }
    }, 200);
    return () => clearInterval(interval);
  }, [isPlaying, persistListeningProgress]);

  useEffect(() => {
    const flush = () => {
      void persistListeningProgress(true);
    };
    const sub = AppState.addEventListener('change', (state) => {
      if (state !== 'active') flush();
    });
    if (Platform.OS === 'web' && typeof window !== 'undefined') {
      window.addEventListener('pagehide', flush);
      document.addEventListener('visibilitychange', flush);
      return () => {
        sub.remove();
        window.removeEventListener('pagehide', flush);
        document.removeEventListener('visibilitychange', flush);
      };
    }
    return () => {
      sub.remove();
    };
  }, [persistListeningProgress]);

  // Sleep timer
  useEffect(() => {
    if (!sleepTimerMinutes) return;
    const timeout = setTimeout(() => {
      sleepPausedRef.current = true;
      bumpPlaybackEpoch();
      setPlaying(false);
      const TP = getTrackPlayer();
      if (TP && nativeActiveRef.current) {
        void TP.pause();
      }
      void pauseBgmStem();
      setSleepTimerMinutes(null);
    }, sleepTimerMinutes * 60 * 1000);
    return () => clearTimeout(timeout);
  }, [sleepTimerMinutes, bumpPlaybackEpoch, setPlaying]);

  const unloadBook = useCallback(async (bookId?: string) => {
    if (bookId && activeBook?.id !== bookId) return;
    await persistListeningProgress(true);
    bumpPlaybackEpoch();
    sleepPausedRef.current = false;
    setPlaying(false);
    setActiveBook(null);
    activeBookRef.current = null;
    setActiveChapterIndex(0);
    activeChapterIndexRef.current = 0;
    setActiveChapterId(null);
    activeChapterIdRef.current = null;
    setManifest(EMPTY_SYNC_MANIFEST);
    setPositionMs(0);
    positionMsRef.current = 0;
    setPlaybackError(null);
    setHasBgmStem(false);
    nativeActiveRef.current = false;
    const TP = getTrackPlayer();
    if (TP) {
      try {
        await TP.reset();
      } catch {
        // Player may already be idle.
      }
    }
    await stopBgmStem();
  }, [activeBook, bumpPlaybackEpoch, persistListeningProgress, setPlaying]);

  const refreshManifest = useCallback(
    async (nextManifest: ChapterSyncManifest, audioUrl?: string) => {
      setManifest(nextManifest);
      if (audioUrl && nativeActiveRef.current) {
        const TP = getTrackPlayer();
        if (TP && activeBook && activeChapterId) {
          const prevSec = positionMs / 1000;
          try {
            await TP.reset();
            await TP.add({
              id: activeChapterId,
              url: audioUrl,
              title: activeBook.chapters?.[activeChapterIndex]?.title ?? 'Chapter',
              artist: activeBook.author ?? 'Audiobook Studio',
              album: activeBook.title,
            });
            await TP.seekTo(prevSec);
          } catch {
            // Keep UI synced with updated manifest
          }
        }
      }
    },
    [activeBook, activeChapterId, activeChapterIndex, positionMs],
  );

  const togglePlayPause = useCallback(async () => {
    const nextPlaying = !isPlayingRef.current;
    const TP = getTrackPlayer();
    if (nextPlaying && TP && !nativeActiveRef.current && activeBook) {
      // Prime iOS Safari audio element synchronously during tap gesture before awaiting fetch.
      (TP as { unlock?: () => void }).unlock?.();
      await loadChapter(activeBook, activeChapterIndex, {
        startMs: positionMsRef.current,
      });
      if (!nativeActiveRef.current) {
        setPlaying(false);
        return;
      }
    }
    if (!nextPlaying) {
      bumpPlaybackEpoch();
    } else {
      sleepPausedRef.current = false;
    }
    setPlaying(nextPlaying);
    if (TP && nativeActiveRef.current) {
      try {
        if (nextPlaying) {
          await TP.play();
        } else {
          await TP.pause();
          await persistListeningProgress(true);
        }
      } catch {
        if (nextPlaying) {
          setPlaying(false);
          setPlaybackError('Could not start audio playback.');
        }
      }
    } else if (nextPlaying) {
      setPlaying(false);
    }
    if (nextPlaying && nativeActiveRef.current) {
      await playBgmStem();
      await seekBgmStem(positionMsRef.current);
    } else {
      await pauseBgmStem();
    }
  }, [activeBook, activeChapterIndex, bumpPlaybackEpoch, loadChapter, persistListeningProgress, setPlaying]);

  const seekToMs = useCallback(
    async (ms: number) => {
      const clamped = Math.max(0, Math.min(durationMs, Math.round(ms)));
      setPositionMs(clamped);
      positionMsRef.current = clamped;
      const TP = getTrackPlayer();
      if (TP && nativeActiveRef.current) {
        try {
          await TP.seekTo(clamped / 1000);
        } catch {
          // Ignore on mock timer
        }
      }
      await seekBgmStem(clamped);
      await persistListeningProgress(true);
    },
    [durationMs, persistListeningProgress],
  );

  const skipByMs = useCallback(
    async (deltaMs: number) => {
      await seekToMs(positionMs + deltaMs);
    },
    [positionMs, seekToMs],
  );

  const skipChapter = useCallback(
    async (direction: -1 | 1) => {
      const book = activeBookRef.current;
      if (!book || chapterLoadingRef.current) return;
      const resumePlayback = isPlayingRef.current;
      await ensureReadyRef.current();
      await skipToAdjacentChapter({
        chapters: book.chapters,
        currentChapterIndex: activeChapterIndexRef.current,
        direction,
        resumePlayback,
        loadChapter: (nextIndex) =>
          loadChapterInternal(
            book,
            nextIndex,
            resolveStartMs(book, nextIndex, { resume: true }),
          ),
        startPlayback,
      });
    },
    [loadChapterInternal, resolveStartMs, startPlayback],
  );

  const skipToPreviousChapter = useCallback(async () => {
    await skipChapter(-1);
  }, [skipChapter]);

  const skipToNextChapter = useCallback(async () => {
    await skipChapter(1);
  }, [skipChapter]);

  const setBgmVolume = useCallback((next: number) => {
    setBgmVolumeState(next);
    applyBgmVolume(next);
  }, []);

  const setBgmMuted = useCallback((next: boolean) => {
    setBgmMutedState(next);
    applyBgmMuted(next);
  }, []);

  useEffect(() => {
    return () => {
      void stopBgmStem();
    };
  }, []);

  const setPlaybackRate = useCallback(async (rate: number) => {
    const clamped = Math.max(0.75, Math.min(2.0, rate));
    setPlaybackRateState(clamped);
    const TP = getTrackPlayer();
    if (TP && nativeActiveRef.current) {
      try {
        await TP.setRate(clamped);
      } catch {
        // Ignore on mock timer
      }
    }
  }, []);

  const value = useMemo<AudioPlayerContextValue>(
    () => ({
      activeBook,
      activeChapterIndex,
      activeChapterId,
      manifest,
      activeLineIndex,
      isPlaying,
      positionMs,
      durationMs,
      playbackRate,
      sleepTimerMinutes,
      chapterLoading,
      playbackError,
      canSkipPreviousChapter,
      canSkipNextChapter,
      loadChapter,
      unloadBook,
      refreshManifest,
      togglePlayPause,
      seekToMs,
      skipByMs,
      skipToPreviousChapter,
      skipToNextChapter,
      setPlaybackRate,
      setSleepTimer: setSleepTimerMinutes,
      bgmVolume,
      bgmMuted,
      hasBgmStem,
      setBgmVolume,
      setBgmMuted,
    }),
    [
      activeBook,
      activeChapterIndex,
      activeChapterId,
      manifest,
      activeLineIndex,
      isPlaying,
      positionMs,
      durationMs,
      playbackRate,
      sleepTimerMinutes,
      chapterLoading,
      playbackError,
      canSkipPreviousChapter,
      canSkipNextChapter,
      loadChapter,
      unloadBook,
      refreshManifest,
      togglePlayPause,
      seekToMs,
      skipByMs,
      skipToPreviousChapter,
      skipToNextChapter,
      setPlaybackRate,
      bgmVolume,
      bgmMuted,
      hasBgmStem,
      setBgmVolume,
      setBgmMuted,
    ],
  );

  return <AudioPlayerContext.Provider value={value}>{children}</AudioPlayerContext.Provider>;
}

export function useAudioPlayer(): AudioPlayerContextValue {
  const ctx = useContext(AudioPlayerContext);
  if (!ctx) {
    throw new Error('useAudioPlayer must be used inside AudioPlayerProvider');
  }
  return ctx;
}
