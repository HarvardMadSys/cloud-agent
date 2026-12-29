import type { DraftPlace } from '../composer/useComposerDraft';
import { sideChatKeys } from './sideChatStorage';

/** Where a side chat's draft is kept: it ends with the browser tab. */
export function sideChatDrafts(tabId: string): DraftPlace {
  return {
    key: (userId, threadId) => sideChatKeys(userId, threadId, tabId).draft,
    storage: () => sessionStorage,
    cleared: 'agents:side-chat-drafts-cleared',
    older: bareText,
  };
}

/**
 * Until the end of 2026 a side chat's draft was saved as its bare text. To be deleted, with
 * `DraftPlace.older`, in the release after the first with this function: a draft ends with its
 * browser tab, so few are left by then.
 */
function bareText(saved: string): string | null {
  try {
    return (JSON.parse(saved) as { version?: unknown } | null)?.version === 1 ? null : saved;
  } catch {
    return saved;
  }
}
