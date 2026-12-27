import { Directory, File, Paths } from 'expo-file-system';

const OFFLINE_ROOT_NAME = 'audiobooks_offline';

function getBookDir(bookId: string): Directory {
  return new Directory(Paths.document, OFFLINE_ROOT_NAME, bookId);
}

export function getOfflineChapterAudioFile(bookId: string, chapterIndex: number): File {
  const padded = String(chapterIndex).padStart(3, '0');
  return new File(getBookDir(bookId), `ch_${padded}.m4a`);
}

export function getOfflineChapterSyncFile(bookId: string, chapterIndex: number): File {
  const padded = String(chapterIndex).padStart(3, '0');
  return new File(getBookDir(bookId), `ch_${padded}_sync.json`);
}

export function getOfflineM4bFile(bookId: string): File {
  return new File(getBookDir(bookId), 'book.m4b');
}

export function isBookAvailableOffline(bookId: string): boolean {
  try {
    const dir = getBookDir(bookId);
    if (!dir.exists) return false;
    const ch0 = getOfflineChapterAudioFile(bookId, 0);
    const m4b = getOfflineM4bFile(bookId);
    return ch0.exists || m4b.exists;
  } catch {
    return false;
  }
}

export async function downloadChapterOffline(
  bookId: string,
  chapterIndex: number,
  audioUrl: string,
  syncJsonUrl: string,
): Promise<{ audioUri: string; syncUri: string }> {
  const dir = getBookDir(bookId);
  if (!dir.exists) {
    dir.create({ intermediates: true, idempotent: true });
  }
  const audioDest = getOfflineChapterAudioFile(bookId, chapterIndex);
  const syncDest = getOfflineChapterSyncFile(bookId, chapterIndex);

  const downloadedAudio = await File.downloadFileAsync(audioUrl, audioDest, { idempotent: true });
  const downloadedSync = await File.downloadFileAsync(syncJsonUrl, syncDest, { idempotent: true });
  return { audioUri: downloadedAudio.uri, syncUri: downloadedSync.uri };
}

export async function downloadM4bOffline(bookId: string, m4bUrl: string): Promise<string> {
  const dir = getBookDir(bookId);
  if (!dir.exists) {
    dir.create({ intermediates: true, idempotent: true });
  }
  const dest = getOfflineM4bFile(bookId);
  const downloaded = await File.downloadFileAsync(m4bUrl, dest, { idempotent: true });
  return downloaded.uri;
}

export function deleteOfflineBook(bookId: string): void {
  const dir = getBookDir(bookId);
  if (dir.exists) {
    dir.delete();
  }
}
