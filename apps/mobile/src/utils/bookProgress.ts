export const PIPELINE_STEPS = [
  'parsing',
  'directing',
  'awaiting_cast_review',
  'rendering',
  'ready',
] as const;

export type BookProgressInput = {
  status: string;
  progress_json?: Record<string, unknown> | null;
};

export type BookProgressDisplay = {
  pipelineText: string;
  positionText: string;
  stageLabel: string;
  stageNumber: number;
  stageCount: number;
  ratio: number;
  percentLabel: string;
  etaText: string;
  indeterminate: boolean;
};

function asNumber(value: unknown, fallback = 0): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function asText(value: unknown): string {
  return typeof value === 'string' ? value.trim() : '';
}

function clampRatio(value: number): number {
  if (!Number.isFinite(value)) return 0.04;
  return Math.min(1, Math.max(0.04, value));
}

function chapterNumber(progress: Record<string, unknown>, chaptersDone: number): number {
  if (progress.current_chapter_index !== undefined && progress.current_chapter_index !== null) {
    return Math.max(1, asNumber(progress.current_chapter_index) + 1);
  }
  return Math.max(1, chaptersDone + 1);
}

function lineNumber(progress: Record<string, unknown>): number | null {
  if (progress.current_line_index !== undefined && progress.current_line_index !== null) {
    return Math.max(1, asNumber(progress.current_line_index) + 1);
  }
  if (progress.lines_done !== undefined && progress.lines_done !== null) {
    const done = asNumber(progress.lines_done);
    const total = asNumber(progress.lines_total);
    if (total > 0 && done >= total) return total;
    return Math.max(1, done + (done > 0 ? 0 : 1));
  }
  return null;
}

function rawProgressRatio(
  progress: Record<string, unknown>,
  chaptersDone: number,
  chaptersTotal: number,
): number {
  const bookLinesTotal = asNumber(progress.book_lines_total);
  const bookLinesDone = asNumber(progress.book_lines_done);
  if (bookLinesTotal > 0) {
    return Math.min(1, Math.max(0, bookLinesDone / bookLinesTotal));
  }
  const linesTotal = asNumber(progress.lines_total);
  const linesDone = asNumber(progress.lines_done);
  if (linesTotal > 0) {
    const chapterFraction = Math.min(1, Math.max(0, linesDone / linesTotal));
    return Math.min(1, Math.max(0, (chaptersDone + chapterFraction) / Math.max(1, chaptersTotal)));
  }
  if (chaptersTotal > 0) {
    return Math.min(1, Math.max(0, chaptersDone / chaptersTotal));
  }
  return 0;
}

export function formatRemainingTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) {
    return 'Time remaining unknown';
  }
  if (seconds < 45) {
    return 'Less than a minute remaining';
  }
  const minutes = Math.max(1, Math.round(seconds / 60));
  if (minutes < 60) {
    return `About ${minutes} min remaining`;
  }
  const hours = Math.floor(minutes / 60);
  const remainMinutes = minutes % 60;
  if (remainMinutes === 0) {
    return `About ${hours} hr remaining`;
  }
  return `About ${hours} hr ${remainMinutes} min remaining`;
}

export function estimateRemainingSeconds(
  progress: Record<string, unknown>,
  rawRatio: number,
  nowMs: number,
  options?: { allowBaselineEstimate?: boolean },
): number | null {
  const startedRaw = asText(progress.stage_started_at);
  const startedMs = startedRaw ? Date.parse(startedRaw) : Number.NaN;
  if (Number.isFinite(startedMs) && rawRatio >= 0.05) {
    const elapsedSeconds = (nowMs - startedMs) / 1000;
    if (elapsedSeconds >= 3) {
      return elapsedSeconds * ((1 - rawRatio) / rawRatio);
    }
  }

  if (options?.allowBaselineEstimate) {
    const baseline = asNumber(
      progress.estimated_render_seconds ?? progress.estimated_gpu_seconds,
      Number.NaN,
    );
    if (Number.isFinite(baseline) && baseline > 0) {
      return baseline * (1 - Math.min(Math.max(rawRatio, 0), 0.99));
    }
  }
  return null;
}

function etaTextFor(
  progress: Record<string, unknown>,
  rawRatio: number,
  nowMs: number,
  allowBaselineEstimate: boolean,
): string {
  const remaining = estimateRemainingSeconds(progress, rawRatio, nowMs, {
    allowBaselineEstimate,
  });
  if (remaining === null) {
    return 'Time remaining unknown';
  }
  return formatRemainingTime(remaining);
}

function completedUnitsRatio(done: number, total: number): number {
  if (total <= 0) return 0;
  return Math.min(1, Math.max(0, done / total));
}

function parseRawRatio(progress: Record<string, unknown>): number {
  const pagesTotal = asNumber(progress.pages_total);
  const pagesDone = asNumber(progress.pages_done);
  const itemsTotal = asNumber(progress.items_total);
  const itemsDone = asNumber(progress.items_done);
  const chaptersTotal = asNumber(progress.chapters_total);
  const chaptersDone = asNumber(progress.chapters_done);
  const phase = asText(progress.phase);
  const readTotal = pagesTotal > 0 ? pagesTotal : itemsTotal;
  const readDone = pagesTotal > 0 ? pagesDone : itemsDone;

  if (phase === 'splitting_sentences' && chaptersTotal > 0) {
    const unitsTotal = readTotal + chaptersTotal;
    const unitsDone = readTotal + chaptersDone;
    return completedUnitsRatio(unitsDone, unitsTotal > 0 ? unitsTotal : chaptersTotal);
  }
  if ((phase === 'metadata' || phase === 'splitting_chapters') && readTotal > 0) {
    if (chaptersTotal > 0) {
      return completedUnitsRatio(readTotal, readTotal + chaptersTotal);
    }
    return completedUnitsRatio(readDone, readTotal);
  }
  if (readTotal > 0) {
    return completedUnitsRatio(readDone, readTotal);
  }
  if (chaptersTotal > 0) {
    return completedUnitsRatio(chaptersDone, chaptersTotal);
  }
  return 0;
}

function parsePositionText(progress: Record<string, unknown>): string {
  const phase = asText(progress.phase);
  const pagesTotal = asNumber(progress.pages_total);
  const pagesDone = asNumber(progress.pages_done);
  const itemsTotal = asNumber(progress.items_total);
  const itemsDone = asNumber(progress.items_done);
  const chaptersTotal = asNumber(progress.chapters_total);
  const chaptersDone = asNumber(progress.chapters_done);
  const chapterTitle = asText(progress.current_chapter_title);

  if (phase === 'splitting_sentences' && chaptersTotal > 0) {
    const chapterNo = Math.min(chaptersTotal, Math.max(1, chaptersDone + (chaptersDone >= chaptersTotal ? 0 : 1)));
    const titlePart = chapterTitle ? ` · ${chapterTitle}` : '';
    return `Parsing · Splitting chapter ${chapterNo} of ${chaptersTotal} into sentences${titlePart}`;
  }
  if (phase === 'metadata') {
    if (chaptersTotal > 0) {
      return `Parsing · Filling description and cover · ${chaptersTotal} chapters found`;
    }
    return 'Parsing · Filling description and cover';
  }
  if (phase === 'splitting_chapters') {
    if (chaptersTotal > 0) {
      return `Parsing · ${chaptersDone} of ${chaptersTotal} chapters`;
    }
    if (pagesTotal > 0) {
      return `Parsing · Splitting chapters · ${pagesDone} of ${pagesTotal} pages`;
    }
    if (itemsTotal > 0) {
      return `Parsing · Splitting chapters · ${itemsDone} of ${itemsTotal} sections`;
    }
    return 'Parsing · Splitting chapters';
  }
  if (pagesTotal > 0) {
    return `Parsing · ${Math.min(pagesTotal, Math.max(pagesDone, 0))} of ${pagesTotal} pages`;
  }
  if (itemsTotal > 0) {
    return `Parsing · ${Math.min(itemsTotal, Math.max(itemsDone, 0))} of ${itemsTotal} sections`;
  }
  return 'Parsing book';
}

function directingStageRatio(
  progress: Record<string, unknown>,
  chaptersDone: number,
  chaptersTotal: number,
): number {
  const phase = asText(progress.phase);
  const bookLinesTotal = asNumber(progress.book_lines_total);
  const bookLinesDone = asNumber(progress.book_lines_done);
  const charactersTotal = asNumber(progress.characters_total);
  const charactersDone = asNumber(progress.characters_done);
  const castTotal = asNumber(progress.cast_total);
  const castDone = asNumber(progress.cast_done);

  if (phase === 'reconciling' || phase === 'bios' || phase === 'casting') {
    const biosTotal = Math.max(charactersTotal, 0);
    const biosDone =
      phase === 'casting' || phase === 'bios'
        ? Math.min(Math.max(charactersDone, 0), biosTotal || charactersDone)
        : 0;
    const voicesTotal = phase === 'casting' ? Math.max(castTotal, biosTotal) : biosTotal;
    const voicesDone = phase === 'casting' ? Math.max(castDone, 0) : 0;
    const unitsTotal = bookLinesTotal + biosTotal + voicesTotal;
    const unitsDone = bookLinesDone + biosDone + voicesDone;
    if (unitsTotal > 0) {
      return completedUnitsRatio(unitsDone, unitsTotal);
    }
  }
  return rawProgressRatio(progress, chaptersDone, chaptersTotal);
}

function directingPositionText(
  progress: Record<string, unknown>,
  chaptersDone: number,
  chaptersTotal: number,
): string {
  const phase = asText(progress.phase);
  if (phase === 'reconciling') {
    const charactersTotal = asNumber(progress.characters_total);
    if (charactersTotal > 0) {
      return `Bios · Reconciling ${charactersTotal} characters across the book`;
    }
    return 'Bios · Reconciling character names across the book';
  }
  if (phase === 'bios') {
    const charactersTotal = asNumber(progress.characters_total);
    const charactersDone = asNumber(progress.characters_done);
    if (charactersTotal > 0) {
      return `Bios · ${charactersDone} of ${charactersTotal} characters`;
    }
    return 'Bios · Writing character bios';
  }
  if (phase === 'casting') {
    const castTotal = asNumber(progress.cast_total) || asNumber(progress.characters_total);
    const castDone = asNumber(progress.cast_done);
    if (castTotal > 0) {
      return `Auto-Casting · ${castDone} of ${castTotal} characters`;
    }
    return 'Auto-Casting · Matching voices to characters';
  }
  const chapterTitle = asText(progress.current_chapter_title);
  const hasChapter =
    progress.current_chapter_index !== undefined && progress.current_chapter_index !== null;
  const bookLinesDone = asNumber(progress.book_lines_done);
  const bookLinesTotal = asNumber(progress.book_lines_total);
  const chapterNo = Math.min(chaptersTotal, chapterNumber(progress, chaptersDone));
  if (hasChapter || chapterTitle || bookLinesTotal > 0) {
    const chapterPart = chapterTitle
      ? `Chapter ${chapterNo} of ${chaptersTotal} · ${chapterTitle}`
      : `Chapter ${chapterNo} of ${Math.max(1, chaptersTotal)}`;
    const linePart =
      bookLinesTotal > 0 ? `${bookLinesDone} of ${bookLinesTotal} lines` : '';
    return linePart
      ? `Directing · ${chapterPart} · ${linePart}`
      : `Directing · ${chapterPart}`;
  }
  return `Parsing → Directing (${chaptersDone}/${chaptersTotal}) → Bios → Auto-Casting`;
}

export function formatBookProgress(
  book: BookProgressInput,
  nowMs: number = Date.now(),
): BookProgressDisplay {
  const progress = (book.progress_json ?? {}) as Record<string, unknown>;
  const chaptersDone = Math.max(0, asNumber(progress.chapters_done));
  const chaptersTotal = Math.max(1, asNumber(progress.chapters_total, 1));
  const linesDone = Math.max(0, asNumber(progress.lines_done));
  const linesTotal = Math.max(0, asNumber(progress.lines_total));
  const stageIdx = PIPELINE_STEPS.indexOf(book.status as (typeof PIPELINE_STEPS)[number]);
  const stageNumber = Math.max(1, stageIdx + 1);
  const stageCount = PIPELINE_STEPS.length;
  const stageLabel = book.status.replace(/_/g, ' ');
  const chapterTitle = asText(progress.current_chapter_title);
  const phase = asText(progress.phase);
  const parseRatio = parseRawRatio(progress);
  const directingRatio = directingStageRatio(progress, chaptersDone, chaptersTotal);
  const rawRatio =
    book.status === 'parsing' || book.status === 'uploaded'
      ? parseRatio
      : book.status === 'directing'
        ? directingRatio
        : rawProgressRatio(progress, chaptersDone, chaptersTotal);
  const indeterminate =
    (book.status === 'directing' ||
      book.status === 'rendering' ||
      book.status === 'parsing' ||
      book.status === 'uploaded') &&
    rawRatio <= 0;

  if (book.status === 'rendering') {
    const chapterNo = Math.min(chaptersTotal, chapterNumber(progress, chaptersDone));
    const currentLine = lineNumber(progress);
    const chapterPart = chapterTitle
      ? `Chapter ${chapterNo} of ${chaptersTotal} · ${chapterTitle}`
      : `Chapter ${chapterNo} of ${chaptersTotal}`;
    let linePart = '';
    if (phase === 'mixing') {
      linePart =
        linesTotal > 0
          ? `Mixing audio · ${linesTotal} of ${linesTotal} lines`
          : 'Mixing chapter audio';
    } else if (currentLine !== null && linesTotal > 0) {
      linePart = `Line ${Math.min(currentLine, linesTotal)} of ${linesTotal}`;
    } else if (linesTotal > 0) {
      linePart = `Line ${Math.min(linesDone + 1, linesTotal)} of ${linesTotal}`;
    }

    const positionText = linePart ? `${chapterPart} · ${linePart}` : chapterPart;
    const ratio = clampRatio(rawRatio);
    return {
      pipelineText: `Rendering · ${positionText}`,
      positionText,
      stageLabel,
      stageNumber,
      stageCount,
      ratio,
      percentLabel: `${Math.round(rawRatio * 100)}%`,
      etaText: etaTextFor(progress, rawRatio, nowMs, true),
      indeterminate,
    };
  }

  if (book.status === 'directing') {
    const pipelineText = directingPositionText(progress, chaptersDone, chaptersTotal);
    const ratio = clampRatio(rawRatio);
    return {
      pipelineText,
      positionText: pipelineText,
      stageLabel,
      stageNumber,
      stageCount,
      ratio,
      percentLabel: indeterminate ? 'Working' : `${Math.round(rawRatio * 100)}%`,
      etaText: etaTextFor(progress, rawRatio, nowMs, false),
      indeterminate,
    };
  }

  if (book.status === 'parsing' || book.status === 'uploaded') {
    const pipelineText = parsePositionText(progress);
    const ratio = rawRatio > 0 ? clampRatio(rawRatio) : 0.04;
    return {
      pipelineText,
      positionText: pipelineText,
      stageLabel: book.status === 'uploaded' ? 'parsing' : stageLabel,
      stageNumber: 1,
      stageCount,
      ratio,
      percentLabel: indeterminate ? 'Working' : `${Math.round(rawRatio * 100)}%`,
      etaText: etaTextFor(progress, rawRatio, nowMs, false),
      indeterminate,
    };
  }

  if (book.status === 'awaiting_cast_review') {
    const pipelineText = 'Cast review · Directing, bios, and auto-casting complete';
    return {
      pipelineText,
      positionText: pipelineText,
      stageLabel,
      stageNumber,
      stageCount,
      ratio: 1,
      percentLabel: '100%',
      etaText: 'Time remaining unknown',
      indeterminate: false,
    };
  }

  if (book.status === 'ready') {
    const pipelineText = 'Ready';
    return {
      pipelineText,
      positionText: pipelineText,
      stageLabel,
      stageNumber,
      stageCount,
      ratio: 1,
      percentLabel: '100%',
      etaText: 'Time remaining unknown',
      indeterminate: false,
    };
  }

  const pipelineText = stageLabel;
  return {
    pipelineText,
    positionText: pipelineText,
    stageLabel,
    stageNumber,
    stageCount,
    ratio: clampRatio(rawRatio),
    percentLabel: `${Math.round(rawRatio * 100)}%`,
    etaText: 'Time remaining unknown',
    indeterminate: false,
  };
}
