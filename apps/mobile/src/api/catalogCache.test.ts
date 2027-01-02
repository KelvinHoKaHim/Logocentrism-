import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  clearCatalogCache,
  getCachedBooks,
  getCachedVoices,
  inflightBooksRequest,
  rememberBooksRequest,
  removeCachedBook,
  removeCachedVoice,
  setCachedBooks,
  setCachedVoices,
  upsertCachedBook,
  upsertCachedVoice,
} from './catalogCache.ts';

describe('catalog cache', () => {
  it('returns the last successful books and voices payload', () => {
    clearCatalogCache();
    assert.equal(getCachedBooks(), null);
    setCachedBooks([{ id: 'book-1' } as never]);
    setCachedVoices([{ id: 'voice-1' } as never]);
    assert.equal(getCachedBooks()?.[0]?.id, 'book-1');
    assert.equal(getCachedVoices()?.[0]?.id, 'voice-1');
    clearCatalogCache();
    assert.equal(getCachedBooks(), null);
    assert.equal(getCachedVoices(), null);
  });

  it('reuses an in-flight books request until it settles', async () => {
    clearCatalogCache();
    let resolveBooks: ((value: never[]) => void) | undefined;
    const pending = rememberBooksRequest(
      new Promise<never[]>((resolve) => {
        resolveBooks = resolve;
      }),
    );
    assert.equal(inflightBooksRequest() !== null, true);
    resolveBooks?.([]);
    await pending;
    assert.equal(inflightBooksRequest(), null);
  });

  it('updates cached books and voices after create and delete', () => {
    clearCatalogCache();
    setCachedBooks([{ id: 'book-1' } as never]);
    setCachedVoices([{ id: 'voice-1' } as never]);
    upsertCachedBook({ id: 'book-2' } as never);
    upsertCachedVoice({ id: 'voice-2' } as never);
    assert.deepEqual(
      getCachedBooks()?.map((book) => book.id),
      ['book-2', 'book-1'],
    );
    assert.deepEqual(
      getCachedVoices()?.map((voice) => voice.id),
      ['voice-2', 'voice-1'],
    );
    removeCachedBook('book-1');
    removeCachedVoice('voice-1');
    assert.deepEqual(
      getCachedBooks()?.map((book) => book.id),
      ['book-2'],
    );
    assert.deepEqual(
      getCachedVoices()?.map((voice) => voice.id),
      ['voice-2'],
    );
    clearCatalogCache();
  });
});
