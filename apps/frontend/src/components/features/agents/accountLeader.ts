'use client';

// One tab per signed-in account does the work that is the same in every tab of
// the account: it holds the owner's change stream and watches for
// notifications, and it tells the account's other tabs what the stream said.
//
// The tab holding the account's Web Lock leads, and the others wait in the
// lock's queue and follow. The browser releases a tab's locks when the tab
// closes or crashes and grants the lock to the next tab in the queue at once,
// so a follower takes over without waiting for a clock. The tabs talk over a
// BroadcastChannel. The lock and the channel are both named after the account,
// so a tab still showing another account (after a sign-out, or a sign-in in
// another tab) neither leads this account nor hears it, and a tab with no
// account joins neither. Where either API is missing, every tab does the work
// itself, as before.
import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';

/** A tab leads its account, follows the one that does, or works alone. */
export type AccountRole = 'leader' | 'follower' | 'solo';

/** A message between one account's tabs. Each feature reads its own types. */
export interface AccountMessage {
  type: string;
}

export interface AccountLink {
  role(): AccountRole;
  /** Tell the account's other tabs. A solo tab has none to tell. */
  post<M extends AccountMessage>(message: M): void;
  /** Hear the account's other tabs; returns the unsubscribe. */
  listen(handler: (message: AccountMessage) => void): () => void;
  /** Be told when this tab's role changes; returns the unsubscribe. */
  watchRole(listener: () => void): () => void;
}

const LOCK_PREFIX = 'cloud-agent:agents-leader:';
const CHANNEL_PREFIX = 'cloud-agent:agents-account:';

class Link implements AccountLink {
  private current: AccountRole;
  private readonly roleListeners = new Set<() => void>();
  private readonly handlers = new Set<(message: AccountMessage) => void>();
  private readonly channel: BroadcastChannel | null = null;
  private readonly stop = new AbortController();
  private release: (() => void) | null = null;

  constructor(userId: string) {
    const locks = globalThis.navigator?.locks;
    const name = encodeURIComponent(userId);
    if (typeof locks?.request !== 'function' || typeof BroadcastChannel !== 'function') {
      this.current = 'solo';
      return;
    }
    try {
      this.channel = new BroadcastChannel(CHANNEL_PREFIX + name);
    } catch {
      this.current = 'solo';
      return;
    }
    this.channel.addEventListener('message', (event: MessageEvent<AccountMessage>) => {
      for (const handler of [...this.handlers]) handler(event.data);
    });
    this.current = 'follower';
    locks
      .request(LOCK_PREFIX + name, { signal: this.stop.signal }, () => {
        if (this.stop.signal.aborted) return undefined;
        this.setRole('leader');
        this.post({ type: 'leader' });
        // Held until this tab leaves the account.
        return new Promise<void>((resolve) => {
          this.release = resolve;
        });
      })
      .catch(() => {
        // Leaving while still queued aborts the request. Any other failure
        // leaves this tab to do its account's work alone, as before.
        if (!this.stop.signal.aborted) this.setRole('solo');
      });
  }

  role(): AccountRole {
    return this.current;
  }

  post<M extends AccountMessage>(message: M): void {
    if (this.current === 'solo' || this.stop.signal.aborted) return;
    try {
      this.channel?.postMessage(message);
    } catch {
      // A closed channel has no one left to tell.
    }
  }

  listen(handler: (message: AccountMessage) => void): () => void {
    this.handlers.add(handler);
    return () => this.handlers.delete(handler);
  }

  watchRole(listener: () => void): () => void {
    this.roleListeners.add(listener);
    return () => this.roleListeners.delete(listener);
  }

  close(): void {
    this.stop.abort();
    this.release?.();
    this.release = null;
    this.handlers.clear();
    this.channel?.close();
  }

  private setRole(next: AccountRole): void {
    if (this.current === next) return;
    this.current = next;
    for (const listener of [...this.roleListeners]) listener();
  }
}

const links = new Map<string, { link: Link; users: number }>();

/** Join this tab to `userId`'s tabs; the last to leave releases the lock. */
function joinAccount(userId: string): { link: AccountLink; leave: () => void } {
  let entry = links.get(userId);
  if (!entry) {
    entry = { link: new Link(userId), users: 0 };
    links.set(userId, entry);
  }
  entry.users += 1;
  const joined = entry;
  let left = false;
  return {
    link: joined.link,
    leave: () => {
      if (left) return;
      left = true;
      joined.users -= 1;
      // A remount in the same commit joins again before this runs, and keeps
      // the tab's place.
      queueMicrotask(() => {
        if (joined.users > 0 || links.get(userId) !== joined) return;
        links.delete(userId);
        joined.link.close();
      });
    },
  };
}

/** This tab's link to the signed-in account's other tabs; null without an account. */
export function useAccountLink(userId: string | undefined): AccountLink | null {
  const [link, setLink] = useState<{ userId: string; link: AccountLink } | null>(null);
  useEffect(() => {
    if (!userId) return undefined;
    const joined = joinAccount(userId);
    setLink({ userId, link: joined.link });
    return joined.leave;
  }, [userId]);
  return link && link.userId === userId ? link.link : null;
}

/** Whether this tab leads, follows or works alone; null until it has joined. */
export function useAccountRole(link: AccountLink | null): AccountRole | null {
  const subscribe = useCallback(
    (listener: () => void) => (link ? link.watchRole(listener) : () => undefined),
    [link],
  );
  return useSyncExternalStore(
    subscribe,
    () => link?.role() ?? null,
    () => null,
  );
}
