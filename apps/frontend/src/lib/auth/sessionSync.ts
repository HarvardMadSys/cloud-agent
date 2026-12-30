// Tell this browser's other Agents tabs whose session the cookie now holds: signing in as another
// account in one tab changes every tab's. And which accounts signed out, since each tab keeps some
// of what was typed in it by itself.
//
// BroadcastChannel also delivers a message to the sending tab's other objects, so each tab keeps
// one object for both. Where it is unavailable the focus check in `AuthProvider` still applies.

const CHANNEL = 'cloud-agent:session';

/** Null when signed out. */
interface SessionSyncMessage {
  userId: string | null;
}

interface SignOutMessage {
  signedOut: string[];
}

let channel: BroadcastChannel | null | undefined;

function tabChannel(): BroadcastChannel | null {
  if (channel === undefined) {
    try {
      channel = typeof BroadcastChannel === 'undefined' ? null : new BroadcastChannel(CHANNEL);
    } catch {
      channel = null;
    }
  }
  return channel;
}

function announce(message: SessionSyncMessage | SignOutMessage): void {
  try {
    tabChannel()?.postMessage(message);
  } catch {
    // The other tabs fall back to checking when they are next looked at.
  }
}

function listen(handler: (message: SessionSyncMessage | SignOutMessage) => void): () => void {
  const target = tabChannel();
  if (!target) return () => undefined;
  const onMessage = (event: MessageEvent) => handler(event.data);
  target.addEventListener('message', onMessage);
  return () => target.removeEventListener('message', onMessage);
}

export function announceSession(userId: string | null): void {
  announce({ userId });
}

export function listenForSession(handler: (message: SessionSyncMessage) => void): () => void {
  return listen((message) => 'userId' in message && handler(message));
}

/** Not for a session that ended in another way, as by a new password. */
export function announceSignOut(userIds: string[]): void {
  announce({ signedOut: userIds });
}

export function listenForSignOut(handler: (userIds: string[]) => void): () => void {
  return listen((message) => 'signedOut' in message && handler(message.signedOut));
}
