const KEY_PREFIX = 'audiobook_offline_';

function storageKey(bookId: string): string {
  return `${KEY_PREFIX}${bookId}`;
}

function getLocalStorage(): Storage | null {
  try {
    if (typeof window !== 'undefined' && window.localStorage) {
      return window.localStorage;
    }
  } catch {
    // Ignore storage access errors in restricted web contexts
  }
  return null;
}

export function isBookAvailableOffline(bookId: string): boolean {
  const ls = getLocalStorage();
  if (!ls) return false;
  return ls.getItem(storageKey(bookId)) === '1';
}

export async function downloadChapterOffline(
  bookId: string,
  _chapterIndex: number,
  audioUrl: string,
  syncJsonUrl: string,
): Promise<{ audioUri: string; syncUri: string }> {
  getLocalStorage()?.setItem(storageKey(bookId), '1');
  return { audioUri: audioUrl, syncUri: syncJsonUrl };
}

export async function downloadM4bOffline(bookId: string, m4bUrl: string): Promise<string> {
  getLocalStorage()?.setItem(storageKey(bookId), '1');
  if (typeof document !== 'undefined' && m4bUrl) {
    const anchor = document.createElement('a');
    anchor.href = m4bUrl;
    anchor.download = `${bookId}.m4b`;
    anchor.rel = 'noopener noreferrer';
    document.body.appendChild(anchor);
    anchor.click();
    document.body.removeChild(anchor);
  }
  return m4bUrl;
}

export function deleteOfflineBook(bookId: string): void {
  getLocalStorage()?.removeItem(storageKey(bookId));
}
