import type { ChapterSummaryResponse } from '@/api/generated';

export const UNRENDERED_CHAPTER_ERROR = 'This chapter is not rendered yet.';

/** A chapter can be opened only after its audio has been rendered. */
export function isChapterRendered(
  chapter: Pick<ChapterSummaryResponse, 'status'> | null | undefined,
): boolean {
  return chapter?.status === 'ready';
}

export function findChapterByIndex(
  chapters: ChapterSummaryResponse[] | undefined,
  chapterIndex: number,
): ChapterSummaryResponse | undefined {
  return chapters?.find((chapter) => chapter.chapter_index === chapterIndex);
}

export function orderedChapters(
  chapters: ChapterSummaryResponse[] | undefined,
): ChapterSummaryResponse[] {
  return [...(chapters ?? [])].sort((a, b) => a.chapter_index - b.chapter_index);
}

export function getAdjacentChapter(
  chapters: ChapterSummaryResponse[] | undefined,
  currentChapterIndex: number,
  direction: -1 | 1,
): ChapterSummaryResponse | null {
  const ordered = orderedChapters(chapters);
  const position = ordered.findIndex((chapter) => chapter.chapter_index === currentChapterIndex);
  if (position < 0) return null;
  return ordered[position + direction] ?? null;
}

export function canSkipToPreviousChapter(
  chapters: ChapterSummaryResponse[] | undefined,
  currentChapterIndex: number,
): boolean {
  return getAdjacentChapter(chapters, currentChapterIndex, -1) !== null;
}

export function canSkipToNextChapter(
  chapters: ChapterSummaryResponse[] | undefined,
  currentChapterIndex: number,
): boolean {
  return getAdjacentChapter(chapters, currentChapterIndex, 1) !== null;
}
