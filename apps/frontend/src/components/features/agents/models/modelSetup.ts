'use client';

// How far setting up the provider's models is. It is the account's, not a page's: the owner may
// press in the composer, start a task on the first model and find the rest being added in Settings.
// What runs it (`runModelSetup.ts`) and draws it (`ModelSetupProgress.tsx`) loads when offered.

import { useSyncExternalStore } from 'react';
import type { SetupProgress } from '@/lib/api/modelSetup';
import type { Message } from '@/lib/i18n/translate';
import { accountSession } from '@/components/features/profile/accountResource';

export interface ModelSetup {
  /** Whether the provider makes the account, or the owner came back from signing in there. */
  createsAccount: boolean;
  progress: SetupProgress;
  /** Every model has been checked, and the connection is as it will be. */
  done: boolean;
  /** The control pressed had focus, so what takes its place gets it. */
  focus: boolean;
}

interface Standing {
  setup: ModelSetup | null;
  /** Why the last one ended with nothing saved, until a button to try again has said it. */
  failure: { message: Message; focus: boolean; at: number } | null;
}

const NOTHING: Standing = { setup: null, failure: null };

let standing: Standing & { session?: number } = NOTHING;
const listeners = new Set<() => void>();

export function setModelSetup(next: Partial<Standing>) {
  standing = { ...NOTHING, ...next, session: accountSession() };
  listeners.forEach((listener) => listener());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/** Another account sees nothing of it. */
function read(): Standing {
  return standing.session === undefined || standing.session === accountSession()
    ? standing
    : NOTHING;
}

export function useModelSetup(): Standing {
  return useSyncExternalStore(subscribe, read, () => NOTHING);
}
