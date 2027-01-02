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
  refreshProgress: () => Promise<void>;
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
  const { user, isSignedIn } = useAuth();
  const userId = user?.id ?? null;
  const [snapshot, setSnapshot] = useState<ListeningProgressSnapshot>(EMPTY_SNAPSHOT);
  const [ready, setReady] = useState(false);
  const snapshotRef = useRef<ListeningProgressSnapshot>(EMPTY_SNAPSHOT);

  const persist = useCallback(
    async (next: ListeningProgressSnapshot) => {
      snapshotRef.current = next;
      setSnapshot(next);
      await writeLocalSnapshot(userId, next);
    },
    [userId],
  );

  const refreshProgress = useCallback(async () => {
    const local = await readLocalSnapshot(userId);
    let next = local;
    try {
      const remote = await apiClient.getListeningProgress();
      next = mergeProgressSnapshots(local, {
        last: remote.last ?? null,
        chapters: remote.chapters ?? [],
      });
    } catch {
      next = local;
    }
    await persist(next);
    setReady(true);
  }, [persist, userId]);

  useEffect(() => {
    setReady(false);
    void refreshProgress();
  }, [refreshProgress, isSignedIn]);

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

  const getChapterProgress = useCallback(
    (bookId: string, chapterId: string) =>
      snapshot.chapters.find(
        (item) => chapterProgressKey(item.book_id, item.chapter_id) === chapterProgressKey(bookId, chapterId),
      ) ?? null,
    [snapshot.chapters],
  );

  const value = useMemo<ListeningProgressContextValue>(
    () => ({
      snapshot,
      ready,
      getChapterProgress,
      saveProgress,
      refreshProgress,
    }),
    [getChapterProgress, ready, refreshProgress, saveProgress, snapshot],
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
