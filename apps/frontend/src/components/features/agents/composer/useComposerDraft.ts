'use client';

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useSyncExternalStore,
  type Dispatch,
  type MutableRefObject,
  type SetStateAction,
} from 'react';

import { forgetComposerDraft } from '../githubReturn';

export interface ComposerDraftSnapshot {
  readonly scope: string;
  readonly value: string;
  readonly revision: number;
}

/**
 * A chat's draft without its text. Holding this does not draw anything again when the text changes:
 * only the component that shows it reads it, with `useComposerDraftValue`.
 */
export interface ComposerDraftStore {
  setValue: Dispatch<SetStateAction<string>>;
  capture: () => ComposerDraftSnapshot;
  acknowledge: (sent: ComposerDraftSnapshot) => void;
  /**
   * The draft went out with a send the page shows elsewhere: the box is empty at once, while
   * storage keeps the text until `acknowledge` or `restore`, so a reload during the send still has
   * it.
   */
  hold: (sent: ComposerDraftSnapshot) => void;
  /** The held send failed: its text is the draft again, ahead of anything typed since. */
  restore: (sent: ComposerDraftSnapshot) => void;
  subscribe: (onChange: () => void) => () => void;
}

/** Where one kind of draft is kept. */
export interface DraftPlace {
  key: (userId: string, threadId: string) => string;
  storage: () => Storage;
  /** The event that an account's drafts are forgotten, with the account as its detail. */
  cleared: string;
  /** The text of a draft that was saved in an older form, or null. */
  older?: (saved: string) => string | null;
  /** The text in a draft that holds more than that. */
  text?: (value: string) => string;
  /** The draft if the send of `held` fails, for boxes that go on showing what was sent. */
  putBack?: (held: string, since: string) => string;
}

interface DraftEntry {
  userId?: string;
  place: DraftPlace;
  snapshot: ComposerDraftSnapshot;
  storageKey: string | null;
  persisted: boolean;
  /** The draft a send took from the box, until that send is answered. */
  held: ComposerDraftSnapshot | null;
}

function unchangedSince(entry: DraftEntry | undefined, sent: ComposerDraftSnapshot): boolean {
  if (!entry) return false;
  const { snapshot } = entry;
  if (snapshot.revision === sent.revision) return snapshot.value === sent.value;
  return entry.held === sent && snapshot.revision === sent.revision + 1 && snapshot.value === '';
}

/** What the box holds if the send of `held` fails. */
function putBack({ place }: DraftEntry, held: ComposerDraftSnapshot, typed: string): string {
  if (place.putBack) return place.putBack(held.value, typed);
  return typed.trim() ? `${held.value}\n\n${typed}` : held.value;
}

const hasText = (place: DraftPlace, value: string) => (place.text?.(value) ?? value) !== '';

function draftKeyPrefix(userId: string): string {
  return `agents.composer.draft.${encodeURIComponent(userId)}:`;
}

export function composerDraftStorageKey(userId: string, threadId: string): string {
  return `${draftKeyPrefix(userId)}${encodeURIComponent(threadId)}`;
}

const DRAFTS_CLEARED = 'agents:composer-drafts-cleared';

export const TASK_DRAFTS: DraftPlace = {
  key: composerDraftStorageKey,
  storage: () => localStorage,
  cleared: DRAFTS_CLEARED,
};

/**
 * Forget an account's unsent drafts as it signs out, so whoever uses this browser next does not
 * find them.
 */
export function clearComposerDrafts(userId?: string): void {
  if (!userId) return;
  const prefix = draftKeyPrefix(userId);
  try {
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith(prefix)) localStorage.removeItem(key);
    }
  } catch {
    /* Signing out still succeeds when storage is unavailable. */
  }
  forgetComposerDraft(userId);
  window.dispatchEvent(new CustomEvent(DRAFTS_CLEARED, { detail: userId }));
}

function isSavedDraft(draft: unknown): draft is { value: string; revision: number } {
  return (
    draft !== null &&
    typeof draft === 'object' &&
    'version' in draft &&
    draft.version === 1 &&
    'value' in draft &&
    typeof draft.value === 'string' &&
    'revision' in draft &&
    typeof draft.revision === 'number' &&
    Number.isSafeInteger(draft.revision) &&
    draft.revision >= 0
  );
}

function readDraft(
  place: DraftPlace,
  storageKey: string | null,
): {
  value: string;
  revision: number;
  persisted: boolean;
} {
  if (!storageKey) return { value: '', revision: 0, persisted: false };
  try {
    const raw = place.storage().getItem(storageKey);
    const older = raw && place.older?.(raw);
    if (older) return { value: older, revision: 0, persisted: true };
    const draft: unknown = raw ? JSON.parse(raw) : null;
    if (isSavedDraft(draft)) {
      return { value: draft.value, revision: draft.revision, persisted: true };
    }
    return { value: '', revision: 0, persisted: true };
  } catch {
    return { value: '', revision: 0, persisted: false };
  }
}

/** Whether a draft that was saved is no longer stored. */
function draftCleared(place: DraftPlace, storageKey: string): boolean {
  try {
    return place.storage().getItem(storageKey) === null;
  } catch {
    return false;
  }
}

function persist(entry: DraftEntry): void {
  if (!entry.storageKey) return;
  try {
    // Keep the revision even when empty: an older request must not clear a new
    // draft that happens to have the same text after this composer remounts.
    entry.place.storage().setItem(
      entry.storageKey,
      JSON.stringify({
        version: 1,
        // A held message is in no other place, and may wait for a connection for a long time.
        value: entry.held ? putBack(entry, entry.held, entry.snapshot.value) : entry.snapshot.value,
        revision: entry.snapshot.revision,
      }),
    );
    entry.persisted = true;
  } catch {
    entry.persisted = false;
  }
}

/**
 * Change an account's stored draft for one chat from outside its composer, as the next revision.
 */
export function updateStoredComposerDraft(
  userId: string,
  threadId: string,
  update: (value: string) => string,
): void {
  const storageKey = composerDraftStorageKey(userId, threadId);
  const stored = readDraft(TASK_DRAFTS, storageKey);
  persist({
    place: TASK_DRAFTS,
    storageKey,
    snapshot: { scope: storageKey, value: update(stored.value), revision: stored.revision + 1 },
    persisted: stored.persisted,
    held: null,
  });
}

/**
 * Leave `text` as the draft of a chat that has had none. One that was changed, or emptied by a
 * send, stays as it is.
 */
export function offerComposerDraft(userId: string, threadId: string, text: string): void {
  if (draftCleared(TASK_DRAFTS, composerDraftStorageKey(userId, threadId)))
    updateStoredComposerDraft(userId, threadId, () => text);
}

/**
 * The mounted composers. One left while its send was out tells these when that send answers: the
 * chat opened again read the draft before the answer.
 */
const mountedComposers = new Set<
  (sent: ComposerDraftSnapshot, cleared: ComposerDraftSnapshot) => void
>();

function tellMounted(sent: ComposerDraftSnapshot, left: ComposerDraftSnapshot): void {
  for (const composer of [...mountedComposers]) composer(sent, left);
}

/** Takes a message that went out of the stored draft, which keeps what was typed after it. */
function dropSent(entry: DraftEntry, sent: ComposerDraftSnapshot, mounted: boolean): void {
  if (!entry.persisted || !entry.storageKey) return;
  const { scope, value, revision } = entry.snapshot;
  const stored = { scope, value: putBack(entry, sent, value), revision };
  const saved = readDraft(entry.place, entry.storageKey);
  // Another composer or browser tab may have edited this draft meanwhile.
  if (saved.revision !== revision || saved.value !== stored.value) return;
  entry.snapshot = { scope, value, revision: revision + 1 };
  persist(entry);
  if (!mounted) tellMounted(stored, entry.snapshot);
}

interface ComposerDraftOptions {
  userId?: string;
  threadId: string;
  /** The drafts of tasks, unless it says otherwise. */
  place?: DraftPlace;
  /**
   * The draft shown is gone: it went with a send made by a composer since left, or its account
   * signed out.
   */
  onSentElsewhere?: () => void;
}

/**
 * The draft's current text, for the component that draws it. Nothing that component runs after a
 * keystroke may set state again unless something changed: React refuses an update after 50 nested
 * ones in a row (error #185), and the refused keystroke vanished from the box.
 */
export function useComposerDraftValue(draft: ComposerDraftStore): string {
  return useSyncExternalStore(draft.subscribe, draft.capture, draft.capture).value;
}

/**
 * A ref that binds a text box to the draft; `forward` also receives the box. The box is not
 * controlled: React resets a controlled box to the value it last drew, so a keystroke it did not
 * draw was erased. Only a change made elsewhere is written into it.
 */
export function useDraftTextBox(
  draft: ComposerDraftStore,
  forward?: MutableRefObject<HTMLTextAreaElement | null>,
): (element: HTMLTextAreaElement | null) => void {
  const box = useRef<HTMLTextAreaElement | null>(null);
  const show = useCallback(() => {
    const element = box.current;
    const { value } = draft.capture();
    // Typing leaves the two equal, so this never touches a box being typed in, or text an input
    // method is still composing.
    if (element && element.value !== value) element.value = value;
  }, [draft]);
  useLayoutEffect(() => {
    show();
    return draft.subscribe(show);
  }, [draft, show]);
  return useCallback(
    (element: HTMLTextAreaElement | null) => {
      box.current = element;
      if (forward) forward.current = element;
      show();
    },
    [forward, show],
  );
}

/** A chat's draft, whose owner is not drawn again on every keystroke. */
export function useComposerDraftStore({
  userId,
  threadId,
  place = TASK_DRAFTS,
  onSentElsewhere,
}: ComposerDraftOptions): ComposerDraftStore {
  const entries = useRef(new Map<string, DraftEntry>());
  const listeners = useRef(new Set<() => void>());
  const rerender = useCallback(() => {
    for (const listener of [...listeners.current]) listener();
  }, []);
  const subscribe = useCallback((onChange: () => void) => {
    listeners.current.add(onChange);
    return () => {
      listeners.current.delete(onChange);
    };
  }, []);
  const storageKey = userId ? place.key(userId, threadId) : null;
  const { cleared } = place;
  const scope = storageKey ?? `anonymous:${encodeURIComponent(threadId)}`;
  const activeScope = useRef(scope);
  activeScope.current = scope;
  const mounted = useRef(false);
  const onSentElsewhereRef = useRef(onSentElsewhere);
  onSentElsewhereRef.current = onSentElsewhere;

  useEffect(() => {
    // Still exactly what was sent, this copy is that message rather than a new draft.
    const clearIfSent = (sent: ComposerDraftSnapshot, cleared: ComposerDraftSnapshot) => {
      const current = entries.current.get(sent.scope);
      if (
        !current ||
        current.snapshot.revision !== sent.revision ||
        current.snapshot.value !== sent.value
      )
        return;
      current.snapshot = cleared;
      if (activeScope.current !== sent.scope) return;
      rerender();
      if (!hasText(current.place, cleared.value)) onSentElsewhereRef.current?.();
    };
    mounted.current = true;
    mountedComposers.add(clearIfSent);
    // A send may have answered between the render that read the draft and this listener: storage
    // then holds a newer one.
    const current = entries.current.get(activeScope.current);
    if (current?.storageKey) {
      const saved = readDraft(current.place, current.storageKey);
      if (saved.persisted && saved.revision > current.snapshot.revision) {
        const sentElsewhere =
          !hasText(current.place, saved.value) && hasText(current.place, current.snapshot.value);
        current.snapshot = {
          scope: current.snapshot.scope,
          value: saved.value,
          revision: saved.revision,
        };
        rerender();
        if (sentElsewhere) onSentElsewhereRef.current?.();
      }
    }
    return () => {
      mounted.current = false;
      mountedComposers.delete(clearIfSent);
    };
  }, [rerender]);

  useEffect(() => {
    const forget = (event: Event) => {
      const { detail } = event as CustomEvent<unknown>;
      if (typeof detail !== 'string') return;
      let shown = false;
      for (const entry of entries.current.values()) {
        if (entry.userId !== detail) continue;
        const { scope, revision } = entry.snapshot;
        entry.snapshot = { scope, value: '', revision: revision + 1 };
        entry.held = null;
        if (scope === activeScope.current) shown = true;
      }
      if (!shown) return;
      rerender();
      onSentElsewhereRef.current?.();
    };
    window.addEventListener(cleared, forget);
    return () => window.removeEventListener(cleared, forget);
  }, [cleared, rerender]);

  if (!entries.current.has(scope)) {
    const saved = readDraft(place, storageKey);
    entries.current.set(scope, {
      userId,
      place,
      snapshot: { scope, value: saved.value, revision: saved.revision },
      storageKey,
      persisted: saved.persisted,
      held: null,
    });
  }

  const setValue: Dispatch<SetStateAction<string>> = useCallback(
    (next) => {
      const current = entries.current.get(scope);
      if (!current) return;
      const value = typeof next === 'function' ? next(current.snapshot.value) : next;
      if (value === current.snapshot.value) return;
      current.snapshot = { scope, value, revision: current.snapshot.revision + 1 };
      persist(current);
      if (activeScope.current === scope) rerender();
    },
    [rerender, scope],
  );

  // The ref also sees updates in the same event, before React commits another render.
  const capture = useCallback(
    (): ComposerDraftSnapshot => entries.current.get(scope)!.snapshot,
    [scope],
  );

  const acknowledge = useCallback(
    (sent: ComposerDraftSnapshot) => {
      const current = entries.current.get(sent.scope);
      if (!current) return;
      const unchanged = unchangedSince(current, sent);
      const held = current.held === sent;
      if (held) current.held = null;
      if (!unchanged) {
        if (held) dropSent(current, sent, mounted.current);
        return;
      }

      if (current.persisted && current.storageKey) {
        const saved = readDraft(current.place, current.storageKey);
        // Another composer or browser tab may have edited this draft meanwhile. Its stored revision
        // wins.
        if (saved.persisted && (saved.revision !== sent.revision || saved.value !== sent.value)) {
          current.snapshot = { scope: sent.scope, value: saved.value, revision: saved.revision };
          if (activeScope.current === sent.scope) rerender();
          return;
        }
      }

      current.snapshot = { scope: sent.scope, value: '', revision: sent.revision + 1 };
      persist(current);
      if (activeScope.current === sent.scope) rerender();
      // Left while the send was out, so the draft on screen is another composer's.
      if (!mounted.current) tellMounted(sent, current.snapshot);
    },
    [rerender],
  );

  const hold = useCallback(
    (sent: ComposerDraftSnapshot) => {
      const current = entries.current.get(sent.scope);
      if (!current || !unchangedSince(current, sent)) return;
      // Not persisted: storage keeps the text until the send is answered.
      current.held = sent;
      current.snapshot = { scope: sent.scope, value: '', revision: sent.revision + 1 };
      if (activeScope.current === sent.scope) rerender();
    },
    [rerender],
  );

  const restore = useCallback(
    (sent: ComposerDraftSnapshot) => {
      const current = entries.current.get(sent.scope);
      if (current?.held !== sent) return;
      current.held = null;
      // Signed out since, by a page this composer was no longer on to hear it.
      if (
        current.persisted &&
        current.storageKey &&
        draftCleared(current.place, current.storageKey)
      )
        return;
      current.snapshot = {
        scope: sent.scope,
        value: putBack(current, sent, current.snapshot.value),
        revision: current.snapshot.revision + 1,
      };
      persist(current);
      if (activeScope.current === sent.scope) rerender();
    },
    [rerender],
  );

  return useMemo(
    () => ({ setValue, capture, acknowledge, hold, restore, subscribe }),
    [setValue, capture, acknowledge, hold, restore, subscribe],
  );
}
