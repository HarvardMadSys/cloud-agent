// Tell this browser's other Agents tabs whose session the cookie now holds: signing in as another
// account in one tab changes every tab's.
//
// BroadcastChannel also delivers a message to the sending tab's other objects, so each tab keeps
// one object for both. Where it is unavailable the focus check in `AuthProvider` still applies.

const CHANNEL = 'cloud-agent:session';

/** Null when signed out. */
interface SessionSyncMessage {
  userId: string | null;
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

export function announceSession(userId: string | null): void {
  try {
    tabChannel()?.postMessage({ userId } satisfies SessionSyncMessage);
  } catch {
    // The other tabs fall back to checking when they are next looked at.
  }
}

export function listenForSession(handler: (message: SessionSyncMessage) => void): () => void {
  const target = tabChannel();
  if (!target) return () => undefined;
  const onMessage = (event: MessageEvent<SessionSyncMessage>) => handler(event.data);
  target.addEventListener('message', onMessage);
  return () => target.removeEventListener('message', onMessage);
}
