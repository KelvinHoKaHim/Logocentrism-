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

export function formatBookProgress(book: BookProgressInput): BookProgressDisplay {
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
    const chapterFraction =
      linesTotal > 0 ? Math.min(1, linesDone / linesTotal) : chaptersDone > 0 ? 1 : 0;
    const ratio = clampRatio((chaptersDone + chapterFraction) / chaptersTotal);
    return {
      pipelineText: `Rendering · ${positionText}`,
      positionText,
      stageLabel,
      stageNumber,
      stageCount,
      ratio,
    };
  }

  if (book.status === 'directing') {
    const pipelineText = `Parsing → Directing (${chaptersDone}/${chaptersTotal}) → Bios → Auto-Casting`;
    return {
      pipelineText,
      positionText: pipelineText,
      stageLabel,
      stageNumber,
      stageCount,
      ratio: clampRatio(Math.max(0.12, chaptersDone / chaptersTotal)),
    };
  }

  if (book.status === 'parsing' || book.status === 'uploaded') {
    const pipelineText = 'Parsing book → Directing → Bios → Auto-Casting';
    return {
      pipelineText,
      positionText: pipelineText,
      stageLabel,
      stageNumber: book.status === 'uploaded' ? 1 : stageNumber,
      stageCount,
      ratio: 0.12,
    };
  }

  const pipelineText = stageLabel;
  return {
    pipelineText,
    positionText: pipelineText,
    stageLabel,
    stageNumber,
    stageCount,
    ratio: clampRatio(chaptersDone / chaptersTotal),
  };
}
