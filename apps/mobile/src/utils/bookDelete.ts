export const PROTECTED_SAMPLE_TITLES = [
  '夜班電車 · 廣東話',
  '夜班電車 · 普通話',
  'A Short Essay on Kant',
] as const;

export type DeleteConfirmStep = 'idle' | 'first' | 'second';
export type DeleteConfirmAction = 'start' | 'continue' | 'confirm' | 'cancel';

export interface DeleteConfirmResult {
  step: DeleteConfirmStep;
  shouldDelete: boolean;
}

export function isProtectedSampleTitle(title: string): boolean {
  return (PROTECTED_SAMPLE_TITLES as readonly string[]).includes(title);
}

export function canShowDeleteBook(book: {
  title: string;
  can_delete?: boolean;
  settings_json?: Record<string, unknown>;
}): boolean {
  if (book.can_delete === false) return false;
  if (isProtectedSampleTitle(book.title)) return false;
  if (book.settings_json?.is_demo) return false;
  return book.can_delete === true;
}

/** Two-step confirmation: start → first → second → delete. Cancel never deletes. */
export function advanceDeleteConfirm(
  step: DeleteConfirmStep,
  action: DeleteConfirmAction,
): DeleteConfirmResult {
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
