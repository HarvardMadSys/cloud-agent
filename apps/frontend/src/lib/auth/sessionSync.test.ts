import { afterEach, expect, it, vi } from 'vitest';

import { listenForSession, listenForSignOut } from './sessionSync';

const stops: (() => void)[] = [];

afterEach(() => {
  for (const stop of stops.splice(0)) stop();
});

/** Say all of them from another tab. */
function hear(messages: unknown[]) {
  const other = new BroadcastChannel('cloud-agent:session');
  for (const message of messages) other.postMessage(message);
  other.close();
}

it('gives each kind of message to the listener for it alone', async () => {
  const session = vi.fn();
  const signOut = vi.fn();
  stops.push(listenForSession(session), listenForSignOut(signOut));

  // Read as a session, the first would say that nobody is signed in.
  hear([{ signedOut: ['first'] }, { userId: 'second' }]);

  await vi.waitFor(() => expect(session).toHaveBeenCalledWith({ userId: 'second' }));
  expect(session).toHaveBeenCalledTimes(1);
  expect(signOut.mock.calls).toEqual([[['first']]]);
});
