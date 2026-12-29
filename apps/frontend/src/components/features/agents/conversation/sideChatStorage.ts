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

export function forgetSideChat(userId: string, threadId: string, sideId: string) {
  localStorage.removeItem(sideChatKeys(userId, threadId, sideId).session);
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
