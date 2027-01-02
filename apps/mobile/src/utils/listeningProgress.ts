export const CHAPTER_COMPLETE_SLACK_MS = 1500;

export type ChapterListeningProgress = {
  book_id: string;
  chapter_id: string;
  chapter_index: number;
  position_ms: number;
  furthest_ms: number;
  duration_ms: number;
  completed: boolean;
  updated_at: string;
};

export type ListeningProgressSnapshot = {
  last: ChapterListeningProgress | null;
  chapters: ChapterListeningProgress[];
};

export function chapterProgressKey(bookId: string, chapterId: string): string {
  return `${bookId}:${chapterId}`;
}

export function isChapterFullyRead(
  progress: Pick<ChapterListeningProgress, 'completed' | 'furthest_ms' | 'duration_ms'> | null | undefined,
  durationMs?: number | null,
): boolean {
  if (!progress) return false;
  if (progress.completed) return true;
  const duration = durationMs && durationMs > 0 ? durationMs : progress.duration_ms;
  if (duration <= 0) return false;
  return progress.furthest_ms >= Math.max(0, duration - CHAPTER_COMPLETE_SLACK_MS);
}

export function chapterReadPercent(
  progress: Pick<ChapterListeningProgress, 'completed' | 'furthest_ms' | 'duration_ms'> | null | undefined,
  durationMs?: number | null,
): number {
  if (isChapterFullyRead(progress, durationMs)) return 100;
  if (!progress) return 0;
  const duration = durationMs && durationMs > 0 ? durationMs : progress.duration_ms;
  if (duration <= 0) return 0;
  return Math.max(0, Math.min(99, Math.round((progress.furthest_ms / duration) * 100)));
}

export function formatChapterReadLabel(percent: number): string {
  return `${Math.max(0, Math.min(100, Math.round(percent)))}% Read`;
}

export function chapterResumeStartMs(
  progress: Pick<ChapterListeningProgress, 'completed' | 'position_ms' | 'furthest_ms' | 'duration_ms'> | null | undefined,
  durationMs?: number | null,
): number {
  if (!progress) return 0;
  if (isChapterFullyRead(progress, durationMs)) return 0;
  const duration = durationMs && durationMs > 0 ? durationMs : progress.duration_ms;
  const start = Math.max(0, Math.round(progress.position_ms));
  if (duration > 0) return Math.min(start, duration);
  return start;
}

export function indexProgressByChapter(
  chapters: ChapterListeningProgress[],
): Record<string, ChapterListeningProgress> {
  const map: Record<string, ChapterListeningProgress> = {};
  for (const item of chapters) {
    map[chapterProgressKey(item.book_id, item.chapter_id)] = item;
  }
  return map;
}

export function chapterListScrollKey(
  bookId: string,
  snapshot: ListeningProgressSnapshot,
): string {
  const lastForBook =
    snapshot.last?.book_id === bookId
      ? snapshot.last.chapter_id
      : (snapshot.chapters.find((item) => item.book_id === bookId)?.chapter_id ?? 'none');
  return `${bookId}:${lastForBook}`;
}

export function lastChapterIndexForBook(
  bookId: string,
  chapters: { id: string; chapter_index: number }[],
  snapshot: ListeningProgressSnapshot,
): number {
  const last = snapshot.last;
  if (last && last.book_id === bookId) {
    const match = chapters.find((chapter) => chapter.id === last.chapter_id);
    if (match) return match.chapter_index;
    if (chapters.some((chapter) => chapter.chapter_index === last.chapter_index)) {
      return last.chapter_index;
    }
  }
  const bookChapters = snapshot.chapters
    .filter((item) => item.book_id === bookId)
    .sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
  if (bookChapters[0]) return bookChapters[0].chapter_index;
  const ordered = [...chapters].sort((a, b) => a.chapter_index - b.chapter_index);
  return ordered[0]?.chapter_index ?? 0;
}

export function mergeProgressSnapshots(
  local: ListeningProgressSnapshot,
  remote: ListeningProgressSnapshot,
): ListeningProgressSnapshot {
  const merged = indexProgressByChapter(local.chapters);
  for (const item of remote.chapters) {
    const key = chapterProgressKey(item.book_id, item.chapter_id);
    const existing = merged[key];
    if (!existing || Date.parse(item.updated_at) >= Date.parse(existing.updated_at)) {
      merged[key] = {
        ...item,
        furthest_ms: Math.max(item.furthest_ms, existing?.furthest_ms ?? 0),
        completed: Boolean(item.completed || existing?.completed),
      };
    } else if (existing) {
      merged[key] = {
        ...existing,
        furthest_ms: Math.max(existing.furthest_ms, item.furthest_ms),
        completed: Boolean(existing.completed || item.completed),
      };
    }
  }
  const chapters = Object.values(merged).sort(
    (a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at),
  );
  const lastCandidates = [local.last, remote.last, chapters[0] ?? null].filter(
    (item): item is ChapterListeningProgress => item !== null,
  );
  lastCandidates.sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
  return {
    last: lastCandidates[0] ?? null,
    chapters,
  };
}

export function applyLocalProgressUpdate(
  snapshot: ListeningProgressSnapshot,
  update: ChapterListeningProgress,
): ListeningProgressSnapshot {
  const key = chapterProgressKey(update.book_id, update.chapter_id);
  const existing = snapshot.chapters.find(
    (item) => chapterProgressKey(item.book_id, item.chapter_id) === key,
  );
  const nextItem: ChapterListeningProgress = {
    ...update,
    furthest_ms: Math.max(update.furthest_ms, existing?.furthest_ms ?? 0, update.position_ms),
    completed:
      update.completed ||
      existing?.completed === true ||
      isChapterFullyRead(
        {
          completed: update.completed,
          furthest_ms: Math.max(update.furthest_ms, existing?.furthest_ms ?? 0, update.position_ms),
          duration_ms: update.duration_ms,
        },
        update.duration_ms,
      ),
  };
  const chapters = [
    nextItem,
    ...snapshot.chapters.filter(
      (item) => chapterProgressKey(item.book_id, item.chapter_id) !== key,
    ),
  ];
  return { last: nextItem, chapters };
}
