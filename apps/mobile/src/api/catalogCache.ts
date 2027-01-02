import type { BookResponse, VoiceResponse } from './generated';

let cachedBooks: BookResponse[] | null = null;
let cachedVoices: VoiceResponse[] | null = null;
let booksInflight: Promise<BookResponse[]> | null = null;
let voicesInflight: Promise<VoiceResponse[]> | null = null;

export function getCachedBooks(): BookResponse[] | null {
  return cachedBooks;
}

export function setCachedBooks(books: BookResponse[]): void {
  cachedBooks = books;
}

export function getCachedVoices(): VoiceResponse[] | null {
  return cachedVoices;
}

export function setCachedVoices(voices: VoiceResponse[]): void {
  cachedVoices = voices;
}

export function clearCatalogCache(): void {
  cachedBooks = null;
  cachedVoices = null;
  booksInflight = null;
  voicesInflight = null;
}

export function upsertCachedBook(book: BookResponse): void {
  if (!cachedBooks) {
    cachedBooks = [book];
    return;
  }
  cachedBooks = [book, ...cachedBooks.filter((item) => item.id !== book.id)];
}

export function removeCachedBook(bookId: string): void {
  if (!cachedBooks) return;
  cachedBooks = cachedBooks.filter((item) => item.id !== bookId);
}

export function upsertCachedVoice(voice: VoiceResponse): void {
  if (!cachedVoices) {
    cachedVoices = [voice];
    return;
  }
  cachedVoices = [voice, ...cachedVoices.filter((item) => item.id !== voice.id)];
}

export function removeCachedVoice(voiceId: string): void {
  if (!cachedVoices) return;
  cachedVoices = cachedVoices.filter((item) => item.id !== voiceId);
}

export function rememberBooksRequest(request: Promise<BookResponse[]>): Promise<BookResponse[]> {
  booksInflight = request;
  return request.finally(() => {
    if (booksInflight === request) {
      booksInflight = null;
    }
  });
}

export function inflightBooksRequest(): Promise<BookResponse[]> | null {
  return booksInflight;
}

export function rememberVoicesRequest(request: Promise<VoiceResponse[]>): Promise<VoiceResponse[]> {
  voicesInflight = request;
  return request.finally(() => {
    if (voicesInflight === request) {
      voicesInflight = null;
    }
  });
}

export function inflightVoicesRequest(): Promise<VoiceResponse[]> | null {
  return voicesInflight;
}
