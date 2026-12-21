import { sideChatKeys } from './sideChatStorage';

/** Where a signed-in owner's side chat draft is kept; '' when signed out, which keeps none. */
export function sideChatDraftKey(
  userId: string | undefined,
  threadId: string,
  tabId: string,
): string {
  return userId ? sideChatKeys(userId, threadId, tabId).draft : '';
}

/** The draft kept under `draftKey`, or '' when there is none or storage cannot be read. */
export function readSideChatDraft(draftKey: string): string {
  try {
    return draftKey ? (sessionStorage.getItem(draftKey) ?? '') : '';
  } catch {
    return '';
  }
}

/** Keep `draft` under `draftKey`, or remove the kept one when `draft` is empty. */
export function storeSideChatDraft(draftKey: string, draft: string): void {
  if (!draftKey) return;
  try {
    if (draft) sessionStorage.setItem(draftKey, draft);
    else sessionStorage.removeItem(draftKey);
  } catch {
    // Switching tabs still preserves the in-memory draft.
  }
}
