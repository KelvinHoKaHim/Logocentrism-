import assert from 'node:assert/strict';
import test from 'node:test';

function advanceDeleteConfirm(step, action) {
  if (action === 'cancel') {
    return { step: 'idle', shouldDelete: false };
  }
  if (action === 'start' && step === 'idle') {
    return { step: 'first', shouldDelete: false };
  }
  if (action === 'continue' && step === 'first') {
    return { step: 'second', shouldDelete: false };
  }
  if (action === 'confirm' && step === 'second') {
    return { step: 'idle', shouldDelete: true };
  }
  return { step, shouldDelete: false };
}

test('delete requires two separate confirmations', () => {
  const started = advanceDeleteConfirm('idle', 'start');
  assert.equal(started.step, 'first');
  assert.equal(started.shouldDelete, false);

  const continued = advanceDeleteConfirm(started.step, 'continue');
  assert.equal(continued.step, 'second');
  assert.equal(continued.shouldDelete, false);

  const confirmed = advanceDeleteConfirm(continued.step, 'confirm');
  assert.equal(confirmed.shouldDelete, true);
});

test('cancel at either confirmation leaves the book unchanged', () => {
  const first = advanceDeleteConfirm('idle', 'start');
  const cancelledFirst = advanceDeleteConfirm(first.step, 'cancel');
  assert.equal(cancelledFirst.step, 'idle');
  assert.equal(cancelledFirst.shouldDelete, false);

  const second = advanceDeleteConfirm(first.step, 'continue');
  const cancelledSecond = advanceDeleteConfirm(second.step, 'cancel');
  assert.equal(cancelledSecond.step, 'idle');
  assert.equal(cancelledSecond.shouldDelete, false);
});

test('confirming the first dialog does not delete the book', () => {
  const premature = advanceDeleteConfirm('first', 'confirm');
  assert.equal(premature.shouldDelete, false);
  assert.equal(premature.step, 'first');
});

function canShowDeleteBook(book) {
  const protectedTitles = [
    '夜班電車 · 廣東話',
    '夜班電車 · 普通話',
    'A Short Essay on Kant',
  ];
  if (book.can_delete === false) return false;
  if (protectedTitles.includes(book.title)) return false;
  if (book.settings_json?.is_demo) return false;
  return book.can_delete === true;
}

test('shared samples do not show a delete control', () => {
  assert.equal(
    canShowDeleteBook({ title: '夜班電車 · 廣東話', can_delete: true }),
    false,
  );
  assert.equal(
    canShowDeleteBook({ title: 'Owned Notes', can_delete: true }),
    true,
  );
  assert.equal(
    canShowDeleteBook({ title: 'Owned Notes', can_delete: false }),
    false,
  );
});
