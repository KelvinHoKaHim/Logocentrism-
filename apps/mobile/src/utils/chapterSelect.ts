import type { ChapterSummaryResponse } from '@/api/generated';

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
