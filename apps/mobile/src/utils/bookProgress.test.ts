import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { estimateRemainingSeconds, formatBookProgress } from './bookProgress.ts';

describe('formatBookProgress', () => {
  it('keeps a directing fallback when no live chapter position is stored yet', () => {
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

  it('shows fine-grained directing position from finished chunks and lines', () => {
    const display = formatBookProgress({
      status: 'directing',
      progress_json: {
        stage: 'directing',
        chapters_done: 0,
        chapters_total: 10,
        current_chapter_index: 0,
        current_chapter_title: 'Chapter 1',
        current_line_index: 24,
        lines_done: 25,
        lines_total: 80,
        book_lines_done: 25,
        book_lines_total: 400,
        phase: 'directing',
      },
    });
    assert.equal(
      display.pipelineText,
      'Directing · Chapter 1 of 10 · Chapter 1 · 25 of 400 lines',
    );
    assert.equal(display.percentLabel, '6%');
    assert.ok(display.ratio > 0.04);
    assert.equal(display.etaText, 'Time remaining unknown');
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
        book_lines_done: 61,
        book_lines_total: 192,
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
    assert.equal(display.percentLabel, '32%');
    assert.ok(display.ratio > 0.25);
    assert.ok(display.ratio < 0.4);
  });

  it('estimates remaining render time from live pace once progress exists', () => {
    const started = Date.parse('2027-01-02T09:00:00.000Z');
    const now = started + 60_000;
    const remaining = estimateRemainingSeconds(
      {
        stage_started_at: '2027-01-02T09:00:00.000Z',
        book_lines_done: 50,
        book_lines_total: 100,
      },
      0.5,
      now,
    );
    assert.equal(remaining, 60);
    const display = formatBookProgress(
      {
        status: 'rendering',
        progress_json: {
          stage: 'rendering',
          chapters_done: 0,
          chapters_total: 1,
          current_chapter_index: 0,
          current_chapter_title: 'Kowloon Pier',
          current_line_index: 49,
          lines_done: 50,
          lines_total: 100,
          book_lines_done: 50,
          book_lines_total: 100,
          stage_started_at: '2027-01-02T09:00:00.000Z',
        },
      },
      now,
    );
    assert.equal(display.etaText, 'About 1 min remaining');
  });

  it('uses the stored render estimate before live pace exists', () => {
    const display = formatBookProgress({
      status: 'rendering',
      progress_json: {
        stage: 'rendering',
        chapters_done: 0,
        chapters_total: 2,
        book_lines_done: 0,
        book_lines_total: 80,
        estimated_render_seconds: 180,
      },
    });
    assert.equal(display.etaText, 'About 3 min remaining');
    assert.equal(display.indeterminate, true);
  });

  it('shows an unknown remaining time when directing has no pace yet', () => {
    const display = formatBookProgress({
      status: 'directing',
      progress_json: {
        stage: 'directing',
        chapters_done: 0,
        chapters_total: 10,
        book_lines_done: 0,
        book_lines_total: 400,
        stage_started_at: '2027-01-02T09:00:00.000Z',
      },
    });
    assert.equal(display.etaText, 'Time remaining unknown');
    assert.equal(display.indeterminate, true);
    assert.equal(display.percentLabel, 'Working');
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
