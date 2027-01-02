import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { formatBookProgress } from './bookProgress.ts';

describe('formatBookProgress', () => {
  it('keeps the directing pipeline text while a book is directing', () => {
    const display = formatBookProgress({
      status: 'directing',
      progress_json: { stage: 'directing', chapters_done: 2, chapters_total: 8 },
    });
    assert.equal(
      display.pipelineText,
      'Parsing → Directing (2/8) → Bios → Auto-Casting',
    );
    assert.equal(display.stageNumber, 2);
  });

  it('shows exact chapter and line position while rendering', () => {
    const display = formatBookProgress({
      status: 'rendering',
      progress_json: {
        stage: 'rendering',
        chapters_done: 1,
        chapters_total: 4,
        current_chapter_index: 1,
        current_chapter_title: 'Kowloon Pier',
        current_line_index: 13,
        lines_done: 13,
        lines_total: 48,
        phase: 'synthesizing',
      },
    });
    assert.equal(
      display.pipelineText,
      'Rendering · Chapter 2 of 4 · Kowloon Pier · Line 14 of 48',
    );
    assert.equal(display.positionText, 'Chapter 2 of 4 · Kowloon Pier · Line 14 of 48');
    assert.equal(display.pipelineText.includes('Parsing → Directing'), false);
    assert.equal(display.pipelineText.includes('Auto-Casting'), false);
    assert.ok(display.ratio > 0.25);
    assert.ok(display.ratio < 0.5);
  });

  it('shows mixing position after every line in the chapter is synthesized', () => {
    const display = formatBookProgress({
      status: 'rendering',
      progress_json: {
        stage: 'rendering',
        chapters_done: 0,
        chapters_total: 1,
        current_chapter_index: 0,
        current_chapter_title: 'Chapter 1: Kowloon Pier',
        current_line_index: 4,
        lines_done: 5,
        lines_total: 5,
        phase: 'mixing',
      },
    });
    assert.equal(
      display.positionText,
      'Chapter 1 of 1 · Chapter 1: Kowloon Pier · Mixing audio · 5 of 5 lines',
    );
  });

  it('omits a missing chapter title without hiding chapter and line totals', () => {
    const display = formatBookProgress({
      status: 'rendering',
      progress_json: {
        stage: 'rendering',
        chapters_done: 0,
        chapters_total: 2,
        current_chapter_index: 0,
        current_line_index: 0,
        lines_done: 0,
        lines_total: 12,
      },
    });
    assert.equal(display.positionText, 'Chapter 1 of 2 · Line 1 of 12');
  });
});
