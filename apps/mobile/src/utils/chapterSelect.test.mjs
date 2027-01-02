import assert from 'node:assert/strict';
import test from 'node:test';

function isChapterRendered(chapter) {
  return chapter?.status === 'ready';
}

test('rendered chapters are selectable', () => {
  assert.equal(isChapterRendered({ status: 'ready' }), true);
});

test('unrendered chapters are not selectable', () => {
  for (const status of ['pending', 'directed', 'rendering', 'failed']) {
    assert.equal(isChapterRendered({ status }), false, status);
  }
  assert.equal(isChapterRendered(null), false);
  assert.equal(isChapterRendered(undefined), false);
});
