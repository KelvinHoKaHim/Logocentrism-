import type { SyncManifestLine } from '@/api/generated';

/**
 * O(log N) binary search returning the active line index for a given playback position (ms).
 * Returns -1 when the list is empty.
 */
export function findActiveLineIndex(lines: SyncManifestLine[], positionMs: number): number {
  const n = lines.length;
  if (n === 0) return -1;
  if (positionMs <= lines[0].start_ms) return 0;
  if (positionMs >= lines[n - 1].start_ms) return n - 1;

  let lo = 0;
  let hi = n - 1;
  let best = 0;

  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    const item = lines[mid];
    if (item.start_ms <= positionMs && positionMs < item.end_ms) {
      return mid;
    }
    if (item.start_ms <= positionMs) {
      best = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return best;
}

export function formatTimeMs(ms: number): string {
  const totalSec = Math.max(0, Math.floor(ms / 1000));
  const mins = Math.floor(totalSec / 60);
  const secs = totalSec % 60;
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}
