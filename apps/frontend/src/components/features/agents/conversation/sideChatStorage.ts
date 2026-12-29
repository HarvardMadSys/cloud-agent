import type { SideChatTab } from '../workspace/useWorkspaceTabs';

/** UI locators are shared across windows; request IDs belong to the record. */
export function sideChatKeys(userId: string, threadId: string, sideId: string) {
  const scope = `${encodeURIComponent(userId)}:${encodeURIComponent(threadId)}:${encodeURIComponent(sideId)}`;
  return {
    session: `agents.sideChat.session.${scope}`,
    draft: `agents.sideChat.draft.${scope}`,
  };
}

/** The tab that already holds this side chat, whether or not it is open. */
export function sideChatTabOf(
  userId: string,
  threadId: string,
  sideThreadId: string,
): SideChatTab['id'] | null {
  const prefix = sideChatKeys(userId, threadId, '').session;
  for (const key of Object.keys(localStorage)) {
    if (!key.startsWith(prefix)) continue;
    try {
      const saved = JSON.parse(localStorage.getItem(key) ?? '') as { threadId?: unknown };
      if (saved?.threadId === sideThreadId)
        return decodeURIComponent(key.slice(prefix.length)) as SideChatTab['id'];
    } catch {
      // The tab itself reports a record that cannot be read.
    }
  }
  return null;
}

/** Record which side chat a new tab opens, as if the tab had made it (`useSideChatSession`). */
export function keepSideChat(
  userId: string,
  threadId: string,
  sideId: string,
  chat: {
    anchorJobId: string;
    sandboxId: string;
    jobId: string;
    threadId: string;
    reviewSent: boolean;
  },
) {
  localStorage.setItem(
    sideChatKeys(userId, threadId, sideId).session,
    JSON.stringify({ ...chat, operation: { id: crypto.randomUUID(), state: 'new' } }),
  );
}

const DELETED_KEPT = 100;
/** Longer than a window is likely to stay open with the tab of a deleted chat. */
const DELETED_KEPT_MS = 7 * 24 * 60 * 60 * 1000;

/** When the side chat of a record was deleted; 0 for one that was not. */
export function deletedAt(raw: string | null): number {
  try {
    const at = (JSON.parse(raw ?? '') as { deletedAt?: unknown } | null)?.deletedAt;
    return typeof at === 'number' ? at : 0;
  } catch {
    return 0;
  }
}

/**
 * Leave in a side chat's record that it was deleted. A tab that finds no record makes a new chat,
 * and another window may still have this one's tab open. Of many marks, those past a week go. What
 * was typed in the chat and never sent goes at once.
 */
export function markSideChatDeleted(key: string) {
  const now = Date.now();
  localStorage.setItem(key, JSON.stringify({ deletedAt: now }));
  sessionStorage.removeItem(key.replace('.session.', '.draft.'));
  Object.keys(localStorage)
    .filter((other) => other.startsWith('agents.sideChat.session.'))
    .map((other) => ({ other, at: deletedAt(localStorage.getItem(other)) }))
    .filter(({ at }) => at > 0)
    .sort((a, b) => b.at - a.at)
    .slice(DELETED_KEPT)
    .filter(({ at }) => now - at > DELETED_KEPT_MS)
    .forEach(({ other }) => localStorage.removeItem(other));
}

export function clearSideChatDrafts(userId?: string): void {
  if (!userId) return;
  try {
    const prefix = `agents.sideChat.draft.${encodeURIComponent(userId)}:`;
    for (const key of Object.keys(sessionStorage)) {
      if (key.startsWith(prefix)) sessionStorage.removeItem(key);
    }
    window.dispatchEvent(new CustomEvent('agents:side-chat-drafts-cleared', { detail: userId }));
  } catch {
    /* Signing out still succeeds when storage is unavailable. */
  }
}
