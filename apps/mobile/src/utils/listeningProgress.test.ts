import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  applyLocalProgressUpdate,
  chapterListScrollKey,
  chapterReadPercent,
  chapterResumeStartMs,
  formatChapterReadLabel,
  isChapterFullyRead,
  lastChapterIndexForBook,
  mergeProgressSnapshots,
  type ChapterListeningProgress,
} from './listeningProgress.ts';

function progress(
  overrides: Partial<ChapterListeningProgress> = {},
): ChapterListeningProgress {
  return {
    book_id: 'book-1',
    chapter_id: 'ch-1',
    chapter_index: 1,
    position_ms: 20_000,
    furthest_ms: 20_000,
    duration_ms: 100_000,
    completed: false,
    updated_at: '2027-01-02T00:00:00.000Z',
    ...overrides,
  };
}

describe('chapter read percent', () => {
  it('shows 0% when a chapter has never been listened', () => {
    assert.equal(chapterReadPercent(null, 100_000), 0);
    assert.equal(formatChapterReadLabel(0), '0% Read');
  });

  it('uses the furthest listened point rather than a rewind', () => {
    assert.equal(
      chapterReadPercent(progress({ position_ms: 5_000, furthest_ms: 42_000 }), 100_000),
      42,
    );
    assert.equal(formatChapterReadLabel(42), '42% Read');
  });

  it('treats a finished chapter as 100% read', () => {
    assert.equal(isChapterFullyRead(progress({ completed: true, furthest_ms: 100_000 })), true);
    assert.equal(chapterReadPercent(progress({ furthest_ms: 99_000 }), 100_000), 100);
  });
});

describe('chapter resume start', () => {
  it('starts from the last position when the chapter is unfinished', () => {
    assert.equal(chapterResumeStartMs(progress({ position_ms: 33_000 }), 100_000), 33_000);
  });

  it('starts from the beginning when the chapter was fully read', () => {
    assert.equal(
      chapterResumeStartMs(progress({ completed: true, position_ms: 100_000 }), 100_000),
      0,
    );
  });
});

describe('chapter list positioning', () => {
  const chapters = [
    { id: 'ch-0', chapter_index: 0 },
    { id: 'ch-1', chapter_index: 1 },
    { id: 'ch-2', chapter_index: 2 },
  ];

  it('positions the first chapter when the book was never read', () => {
    assert.equal(
      lastChapterIndexForBook('book-1', chapters, { last: null, chapters: [] }),
      0,
    );
  });

  it('positions the chapter where the user left off last time', () => {
    assert.equal(
      lastChapterIndexForBook('book-1', chapters, {
        last: progress({ chapter_id: 'ch-2', chapter_index: 2 }),
        chapters: [progress({ chapter_id: 'ch-2', chapter_index: 2 })],
      }),
      2,
    );
  });

  it('changes the scroll key when account progress replaces an empty snapshot', () => {
    assert.equal(chapterListScrollKey('book-1', { last: null, chapters: [] }), 'book-1:none');
    assert.equal(
      chapterListScrollKey('book-1', {
        last: progress({ chapter_id: 'ch-2', chapter_index: 2 }),
        chapters: [progress({ chapter_id: 'ch-2', chapter_index: 2 })],
      }),
      'book-1:ch-2',
    );
  });
});

describe('progress merge', () => {
  it('keeps the newest last pointer and the furthest read amount', () => {
    const local = {
      last: progress({ updated_at: '2027-01-02T00:00:00.000Z', furthest_ms: 10_000 }),
      chapters: [progress({ updated_at: '2027-01-02T00:00:00.000Z', furthest_ms: 10_000 })],
    };
    const remote = {
      last: progress({
        chapter_id: 'ch-2',
        chapter_index: 2,
        updated_at: '2027-01-02T01:00:00.000Z',
        position_ms: 8_000,
        furthest_ms: 8_000,
      }),
      chapters: [
        progress({
          chapter_id: 'ch-2',
          chapter_index: 2,
          updated_at: '2027-01-02T01:00:00.000Z',
          position_ms: 8_000,
          furthest_ms: 8_000,
        }),
      ],
    };
    const merged = mergeProgressSnapshots(local, remote);
    assert.equal(merged.last?.chapter_id, 'ch-2');
    assert.equal(merged.chapters.length, 2);
  });

  it('updates the last pointer when a chapter position is saved', () => {
    const next = applyLocalProgressUpdate(
      { last: null, chapters: [] },
      progress({ position_ms: 12_000, furthest_ms: 12_000 }),
    );
    assert.equal(next.last?.position_ms, 12_000);
    assert.equal(next.chapters.length, 1);
  });
});
