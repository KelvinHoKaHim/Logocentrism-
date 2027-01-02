import type { ChapterSummaryResponse } from '@/api/generated';
import { getAdjacentChapter, isChapterRendered } from '@/utils/chapterSelect';

export type ChapterLoadResult = { ok: true } | { ok: false; error: string };

export type ChapterAdvanceResult = 'stopped' | 'advanced' | 'blocked';
export type ChapterSkipResult = 'noop' | 'loaded' | 'blocked';

export async function advanceAfterChapterEnd(args: {
  chapters: ChapterSummaryResponse[] | undefined;
  currentChapterIndex: number;
  sleepPaused: boolean;
  stillPlaying: boolean;
  loadChapter: (chapterIndex: number) => Promise<ChapterLoadResult>;
  startPlayback: () => Promise<void>;
}): Promise<ChapterAdvanceResult> {
  if (args.sleepPaused || !args.stillPlaying) {
    return 'stopped';
  }
  const next = getAdjacentChapter(args.chapters, args.currentChapterIndex, 1);
  if (!next) {
    return 'stopped';
  }
  if (!isChapterRendered(next)) {
    await args.loadChapter(next.chapter_index);
    return 'blocked';
  }
  const loaded = await args.loadChapter(next.chapter_index);
  if (!loaded.ok) {
    return 'blocked';
  }
  await args.startPlayback();
  return 'advanced';
}

export async function selectChapterWithoutAutoplay(args: {
  chapterIndex: number;
  loadChapter: (chapterIndex: number) => Promise<ChapterLoadResult>;
}): Promise<ChapterLoadResult> {
  return args.loadChapter(args.chapterIndex);
}

export async function skipToAdjacentChapter(args: {
  chapters: ChapterSummaryResponse[] | undefined;
  currentChapterIndex: number;
  direction: -1 | 1;
  resumePlayback: boolean;
  loadChapter: (chapterIndex: number) => Promise<ChapterLoadResult>;
  startPlayback: () => Promise<void>;
}): Promise<ChapterSkipResult> {
  const target = getAdjacentChapter(args.chapters, args.currentChapterIndex, args.direction);
  if (!target) {
    return 'noop';
  }
  const loaded = await args.loadChapter(target.chapter_index);
  if (!loaded.ok) {
    return 'blocked';
  }
  if (args.resumePlayback) {
    await args.startPlayback();
  }
  return 'loaded';
}
