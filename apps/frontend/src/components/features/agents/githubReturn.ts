/**
 * Coming back from GitHub to where the owner left: the composer notes its page and unsent draft
 * before the round trip, and the callback page returns there. Kept in session storage, per tab,
 * and expires.
 */

import { safeReturnTo } from '@/lib/auth/signin';

const RETURN_KEY = 'agents.github.return';
const DRAFT_KEY = 'agents.composer.draft';
const draftKey = (userId?: string) =>
  userId ? `${DRAFT_KEY}:${encodeURIComponent(userId)}` : DRAFT_KEY;
const MAX_AGE_MS = 30 * 60 * 1000;

interface ComposerDraft {
  task: string;
  repo: string;
  runtime: string;
  /** Picked by the owner, never a model the server filled in. */
  chosenModel: string;
  /** The connection `chosenModel` was picked from. */
  chosenModelConnectionId: string;
}

function write(key: string, value: unknown): void {
  try {
    window.sessionStorage.setItem(key, JSON.stringify({ value, savedAt: Date.now() }));
  } catch {
    // Without storage the trip still works; it ends on the integrations settings.
  }
}

function read<T>(key: string): T | null {
  try {
    const raw = window.sessionStorage.getItem(key);
    if (!raw) return null;
    const saved = JSON.parse(raw) as { value?: T; savedAt?: number };
    if (typeof saved.savedAt !== 'number' || Date.now() - saved.savedAt > MAX_AGE_MS) {
      window.sessionStorage.removeItem(key);
      return null;
    }
    return saved.value ?? null;
  } catch {
    return null;
  }
}

function remove(key: string): void {
  try {
    window.sessionStorage.removeItem(key);
  } catch {}
}

/**
 * A path inside this app, as sign-in accepts one: `router.replace` reads a backslash as a slash
 * and drops a tab or newline, so `/\host` would leave for `host`.
 */
function isAppPath(path: unknown): path is string {
  return typeof path === 'string' && safeReturnTo(path) === path;
}

export function rememberReturn(path: string, draft?: ComposerDraft, userId?: string): void {
  if (!isAppPath(path)) return;
  write(RETURN_KEY, path);
  if (draft && (draft.task.trim() || draft.repo)) write(draftKey(userId), draft);
  else remove(draftKey(userId));
}

/** Where the callback should go, once. */
export function takeReturnPath(): string | null {
  const path = read<string>(RETURN_KEY);
  remove(RETURN_KEY);
  return isAppPath(path) ? path : null;
}

/** Forget the draft an account left for the trip, as it signs out or its task is created. */
export function clearReturnDraft(userId?: string): void {
  remove(draftKey(userId));
  remove(DRAFT_KEY);
}

/**
 * The draft to restore, without consuming it: a component may be rendered twice before it commits.
 */
export function peekComposerDraft(userId?: string): ComposerDraft | null {
  const draft = read<ComposerDraft>(draftKey(userId));
  const fields = ['task', 'repo', 'runtime', 'chosenModel', 'chosenModelConnectionId'] as const;
  return draft && fields.every((field) => typeof draft[field] === 'string') ? draft : null;
}

const USED_KEY = 'agents.oauth.usedStates';
const SENT_KEY = 'agents.oauth.sentStates';

const holds = (key: string, state: string) => (read<string[]>(key) ?? []).includes(state);

function add(key: string, state: string): void {
  const states = (read<string[]>(key) ?? []).filter((entry) => entry !== state);
  write(key, [...states, state].slice(-10));
}

/**
 * A callback this tab has already completed. Its code and state work once, so opening the same
 * page again would show an error for a connection that succeeded.
 */
export function callbackAlreadyUsed(state: string): boolean {
  return holds(USED_KEY, state);
}

export function markCallbackUsed(state: string): void {
  add(USED_KEY, state);
}

/**
 * Notes that this tab is sending a callback. Returns whether it had sent it before, as when the
 * page was reloaded while the service was still connecting.
 */
export function noteCallbackSent(state: string): boolean {
  const before = holds(SENT_KEY, state);
  add(SENT_KEY, state);
  return before;
}

export function forgetComposerDraft(userId?: string): void {
  remove(draftKey(userId));
  remove(RETURN_KEY);
}

const GITHUB_ACCESS_REQUEST = 'agents:github-access-request';

/**
 * Hand a trip to GitHub to the new-task composer, when one is on screen, so the owner's draft
 * comes back with them. Returns whether a composer took it.
 */
export function requestGitHubAccess(kind: 'connect' | 'manage'): boolean {
  const request = new CustomEvent(GITHUB_ACCESS_REQUEST, { detail: kind, cancelable: true });
  return !window.dispatchEvent(request);
}

/** Take the trips to GitHub asked for elsewhere on the page. Returns the unsubscribe. */
export function onGitHubAccessRequest(take: (kind: 'connect' | 'manage') => void): () => void {
  const listener = (request: Event) => {
    request.preventDefault();
    take((request as CustomEvent<'connect' | 'manage'>).detail);
  };
  window.addEventListener(GITHUB_ACCESS_REQUEST, listener);
  return () => window.removeEventListener(GITHUB_ACCESS_REQUEST, listener);
}
