import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import type { ChapterSummaryResponse } from '../api/generated.ts';
import {
  canSkipToNextChapter,
  canSkipToPreviousChapter,
  getAdjacentChapter,
  UNRENDERED_CHAPTER_ERROR,
} from '../utils/chapterSelect.ts';
import {
  advanceAfterChapterEnd,
  selectChapterWithoutAutoplay,
  skipToAdjacentChapter,
} from './chapterPlayback.ts';

function chapter(
  chapterIndex: number,
  status: ChapterSummaryResponse['status'] = 'ready',
): ChapterSummaryResponse {
  return {
    id: `ch-${chapterIndex}`,
    book_id: 'book-1',
    chapter_index: chapterIndex,
    title: `Chapter ${chapterIndex + 1}`,
    status,
  };
}

describe('chapter navigation', () => {
  const chapters = [chapter(2), chapter(0), chapter(1)];

  it('walks chapters in book order', () => {
    assert.equal(getAdjacentChapter(chapters, 0, 1)?.chapter_index, 1);
    assert.equal(getAdjacentChapter(chapters, 1, -1)?.chapter_index, 0);
  });

  it('has no previous chapter on the first chapter and no next on the last', () => {
    assert.equal(canSkipToPreviousChapter(chapters, 0), false);
    assert.equal(canSkipToNextChapter(chapters, 0), true);
    assert.equal(canSkipToPreviousChapter(chapters, 2), true);
    assert.equal(canSkipToNextChapter(chapters, 2), false);
    assert.equal(getAdjacentChapter(chapters, 0, -1), null);
    assert.equal(getAdjacentChapter(chapters, 2, 1), null);
  });
});

describe('advanceAfterChapterEnd', () => {
  it('loads the next chapter and starts playback when a chapter finishes', async () => {
    const loaded: number[] = [];
    let started = 0;
    const result = await advanceAfterChapterEnd({
      chapters: [chapter(0), chapter(1), chapter(2)],
      currentChapterIndex: 0,
      sleepPaused: false,
      stillPlaying: true,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
      startPlayback: async () => {
        started += 1;
      },
    });
    assert.equal(result, 'advanced');
    assert.deepEqual(loaded, [1]);
    assert.equal(started, 1);
  });

  it('does not advance after the last chapter finishes', async () => {
    const loaded: number[] = [];
    let started = 0;
    const result = await advanceAfterChapterEnd({
      chapters: [chapter(0), chapter(1)],
      currentChapterIndex: 1,
      sleepPaused: false,
      stillPlaying: true,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
      startPlayback: async () => {
        started += 1;
      },
    });
    assert.equal(result, 'stopped');
    assert.deepEqual(loaded, []);
    assert.equal(started, 0);
  });

  it('does not auto-advance when the sleep timer paused playback', async () => {
    const loaded: number[] = [];
    let started = 0;
    const result = await advanceAfterChapterEnd({
      chapters: [chapter(0), chapter(1)],
      currentChapterIndex: 0,
      sleepPaused: true,
      stillPlaying: false,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
      startPlayback: async () => {
        started += 1;
      },
    });
    assert.equal(result, 'stopped');
    assert.deepEqual(loaded, []);
    assert.equal(started, 0);
  });

  it('stops with the unrendered-chapter error instead of skipping ahead', async () => {
    const loaded: number[] = [];
    let started = 0;
    const result = await advanceAfterChapterEnd({
      chapters: [chapter(0), chapter(1, 'rendering'), chapter(2)],
      currentChapterIndex: 0,
      sleepPaused: false,
      stillPlaying: true,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: false, error: UNRENDERED_CHAPTER_ERROR };
      },
      startPlayback: async () => {
        started += 1;
      },
    });
    assert.equal(result, 'blocked');
    assert.deepEqual(loaded, [1]);
    assert.equal(started, 0);
  });
});

describe('manual chapter selection', () => {
  it('loads the chosen chapter without starting playback', async () => {
    const loaded: number[] = [];
    let started = 0;
    const result = await selectChapterWithoutAutoplay({
      chapterIndex: 2,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
    });
    assert.equal(result.ok, true);
    assert.deepEqual(loaded, [2]);
    assert.equal(started, 0);
  });
});

describe('skipToAdjacentChapter', () => {
  it('loads the next chapter and keeps playing when playback was active', async () => {
    const loaded: number[] = [];
    let started = 0;
    const result = await skipToAdjacentChapter({
      chapters: [chapter(0), chapter(1), chapter(2)],
      currentChapterIndex: 1,
      direction: 1,
      resumePlayback: true,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
      startPlayback: async () => {
        started += 1;
      },
    });
    assert.equal(result, 'loaded');
    assert.deepEqual(loaded, [2]);
    assert.equal(started, 1);
  });

  it('loads the previous chapter and stays paused when playback was paused', async () => {
    const loaded: number[] = [];
    let started = 0;
    const result = await skipToAdjacentChapter({
      chapters: [chapter(0), chapter(1), chapter(2)],
      currentChapterIndex: 1,
      direction: -1,
      resumePlayback: false,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
      startPlayback: async () => {
        started += 1;
      },
    });
    assert.equal(result, 'loaded');
    assert.deepEqual(loaded, [0]);
    assert.equal(started, 0);
  });

  it('does nothing on the first chapter previous skip and last chapter next skip', async () => {
    const loaded: number[] = [];
    const chapters = [chapter(0), chapter(1)];
    const previous = await skipToAdjacentChapter({
      chapters,
      currentChapterIndex: 0,
      direction: -1,
      resumePlayback: true,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
      startPlayback: async () => undefined,
    });
    const next = await skipToAdjacentChapter({
      chapters,
      currentChapterIndex: 1,
      direction: 1,
      resumePlayback: true,
      loadChapter: async (chapterIndex) => {
        loaded.push(chapterIndex);
        return { ok: true };
      },
      startPlayback: async () => undefined,
    });
    assert.equal(previous, 'noop');
    assert.equal(next, 'noop');
    assert.deepEqual(loaded, []);
  });

  it('shows the unrendered-chapter error and does not start playback', async () => {
    let started = 0;
    const result = await skipToAdjacentChapter({
      chapters: [chapter(0), chapter(1, 'pending')],
      currentChapterIndex: 0,
      direction: 1,
      resumePlayback: true,
      loadChapter: async () => ({ ok: false, error: UNRENDERED_CHAPTER_ERROR }),
      startPlayback: async () => {
        started += 1;
      },
    });
    assert.equal(result, 'blocked');
    assert.equal(started, 0);
  });
});
