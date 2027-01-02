import AsyncStorage from '@react-native-async-storage/async-storage';
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import { apiClient } from '@/api/client';
import { useAuth } from '@/auth/AuthProvider';
import {
  applyLocalProgressUpdate,
  chapterProgressKey,
  mergeProgressSnapshots,
  type ChapterListeningProgress,
  type ListeningProgressSnapshot,
} from '@/utils/listeningProgress';

const EMPTY_SNAPSHOT: ListeningProgressSnapshot = { last: null, chapters: [] };

interface ListeningProgressContextValue {
  snapshot: ListeningProgressSnapshot;
  ready: boolean;
  getChapterProgress: (bookId: string, chapterId: string) => ChapterListeningProgress | null;
  saveProgress: (update: Omit<ChapterListeningProgress, 'updated_at'> & { updated_at?: string }) => Promise<void>;
  refreshProgress: () => Promise<ListeningProgressSnapshot>;
  ensureReady: () => Promise<ListeningProgressSnapshot>;
}

const ListeningProgressContext = createContext<ListeningProgressContextValue | null>(null);

function storageKey(userId: string | null): string {
  return `audiobook-studio:listening:v1:${userId ?? 'guest'}`;
}

async function readLocalSnapshot(userId: string | null): Promise<ListeningProgressSnapshot> {
  try {
    const raw = await AsyncStorage.getItem(storageKey(userId));
    if (!raw) return EMPTY_SNAPSHOT;
    const parsed = JSON.parse(raw) as ListeningProgressSnapshot;
    return {
      last: parsed.last ?? null,
      chapters: Array.isArray(parsed.chapters) ? parsed.chapters : [],
    };
  } catch {
    return EMPTY_SNAPSHOT;
  }
}

async function writeLocalSnapshot(
  userId: string | null,
  snapshot: ListeningProgressSnapshot,
): Promise<void> {
  await AsyncStorage.setItem(storageKey(userId), JSON.stringify(snapshot));
}

export function ListeningProgressProvider({ children }: { children: React.ReactNode }) {
  const { user, loading: authLoading } = useAuth();
  const userId = user?.id ?? null;
  const [snapshot, setSnapshot] = useState<ListeningProgressSnapshot>(EMPTY_SNAPSHOT);
  const [ready, setReady] = useState(false);
  const snapshotRef = useRef<ListeningProgressSnapshot>(EMPTY_SNAPSHOT);
  const readyRef = useRef(false);
  const authLoadingRef = useRef(authLoading);
  const userIdRef = useRef(userId);
  const refreshGenerationRef = useRef(0);
  const inflightRef = useRef<Promise<ListeningProgressSnapshot> | null>(null);
  const inflightGenerationRef = useRef(0);
  const waitersRef = useRef<Array<(snapshot: ListeningProgressSnapshot) => void>>([]);

  authLoadingRef.current = authLoading;
  userIdRef.current = userId;

  const persist = useCallback(
    async (next: ListeningProgressSnapshot) => {
      snapshotRef.current = next;
      setSnapshot(next);
      await writeLocalSnapshot(userIdRef.current, next);
    },
    [],
  );

  const notifyReady = useCallback((next: ListeningProgressSnapshot) => {
    readyRef.current = true;
    setReady(true);
    const waiters = waitersRef.current;
    waitersRef.current = [];
    for (const resolve of waiters) resolve(next);
  }, []);

  const refreshProgress = useCallback(async () => {
    if (authLoadingRef.current) {
      return snapshotRef.current;
    }
    const generation = refreshGenerationRef.current;
    if (inflightRef.current && inflightGenerationRef.current === generation) {
      return inflightRef.current;
    }
    const activeUserId = userIdRef.current;
    const run = (async () => {
      const localAccount = await readLocalSnapshot(activeUserId);
      const localGuest = activeUserId ? await readLocalSnapshot(null) : EMPTY_SNAPSHOT;
      let next = mergeProgressSnapshots(localGuest, localAccount);
      try {
        const remote = await apiClient.getListeningProgress();
        next = mergeProgressSnapshots(next, {
          last: remote.last ?? null,
          chapters: remote.chapters ?? [],
        });
      } catch {
        // Keep the merged local snapshot if the account sync is unavailable.
      }
      if (generation !== refreshGenerationRef.current || activeUserId !== userIdRef.current) {
        return snapshotRef.current;
      }
      await persist(next);
      return next;
    })();
    inflightRef.current = run;
    inflightGenerationRef.current = generation;
    try {
      return await run;
    } finally {
      if (inflightRef.current === run) {
        inflightRef.current = null;
      }
    }
  }, [persist]);

  useEffect(() => {
    refreshGenerationRef.current += 1;
    readyRef.current = false;
    setReady(false);
    if (authLoading) {
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const next = await refreshProgress();
        if (cancelled || authLoadingRef.current) return;
        notifyReady(next);
      } catch {
        if (cancelled || authLoadingRef.current) return;
        notifyReady(snapshotRef.current);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [authLoading, notifyReady, refreshProgress, userId]);

  const ensureReady = useCallback(async () => {
    if (readyRef.current && !authLoadingRef.current) {
      return snapshotRef.current;
    }
    return new Promise<ListeningProgressSnapshot>((resolve) => {
      waitersRef.current.push(resolve);
    });
  }, []);

  const saveProgress = useCallback(
    async (update: Omit<ChapterListeningProgress, 'updated_at'> & { updated_at?: string }) => {
      const item: ChapterListeningProgress = {
        ...update,
        updated_at: update.updated_at ?? new Date().toISOString(),
      };
      const next = applyLocalProgressUpdate(snapshotRef.current, item);
      await persist(next);
      try {
        const remote = await apiClient.putListeningProgress({
          book_id: item.book_id,
          chapter_id: item.chapter_id,
          chapter_index: item.chapter_index,
          position_ms: item.position_ms,
          duration_ms: item.duration_ms,
          completed: item.completed,
        });
        await persist(
          mergeProgressSnapshots(next, {
            last: remote.last ?? null,
            chapters: remote.chapters ?? [],
          }),
        );
      } catch {
        // Local storage still keeps the last position if the account sync fails.
      }
    },
    [persist],
  );

  const getChapterProgress = useCallback((bookId: string, chapterId: string) => {
    return (
      snapshotRef.current.chapters.find(
        (item) => chapterProgressKey(item.book_id, item.chapter_id) === chapterProgressKey(bookId, chapterId),
      ) ?? null
    );
  }, []);

  const value = useMemo<ListeningProgressContextValue>(
    () => ({
      snapshot,
      ready,
      getChapterProgress,
      saveProgress,
      refreshProgress,
      ensureReady,
    }),
    [ensureReady, getChapterProgress, ready, refreshProgress, saveProgress, snapshot],
  );

  return (
    <ListeningProgressContext.Provider value={value}>{children}</ListeningProgressContext.Provider>
  );
}

export function useListeningProgress(): ListeningProgressContextValue {
  const ctx = useContext(ListeningProgressContext);
  if (!ctx) {
    throw new Error('useListeningProgress must be used inside ListeningProgressProvider');
  }
  return ctx;
}
