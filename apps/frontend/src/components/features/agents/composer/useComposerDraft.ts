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
 * A chat's draft without its text: what a page needs to send it.
 *
 * Holding this does not draw anything again when the text changes. Only the
 * component that shows the text reads it, with `useComposerDraftValue`, so a
 * keystroke redraws the composer and not the conversation around it.
 */
export interface ComposerDraftStore {
  setValue: Dispatch<SetStateAction<string>>;
  capture: () => ComposerDraftSnapshot;
  acknowledge: (sent: ComposerDraftSnapshot) => void;
  /**
   * The draft went out with a send the page shows elsewhere: the box is empty
   * at once, while storage keeps the text until `acknowledge` or `restore`,
   * so a reload during the send still has it.
   */
  hold: (sent: ComposerDraftSnapshot) => void;
  /** The held send failed: its text is the draft again, ahead of anything typed since. */
  restore: (sent: ComposerDraftSnapshot) => void;
  subscribe: (onChange: () => void) => () => void;
}

interface DraftEntry {
  snapshot: ComposerDraftSnapshot;
  storageKey: string | null;
  persisted: boolean;
  /** The draft a send took from the box, until that send is answered. */
  held: ComposerDraftSnapshot | null;
}

/** Whether nothing was typed since `sent`: the draft is still it, or the box its send emptied. */
function unchangedSince(entry: DraftEntry | undefined, sent: ComposerDraftSnapshot): boolean {
  if (!entry) return false;
  const { snapshot } = entry;
  if (snapshot.revision === sent.revision) return snapshot.value === sent.value;
  return entry.held === sent && snapshot.revision === sent.revision + 1 && snapshot.value === '';
}

/** Every key `composerDraftStorageKey` gives one account starts with this. */
function draftKeyPrefix(userId: string): string {
  return `agents.composer.draft.${encodeURIComponent(userId)}:`;
}

export function composerDraftStorageKey(userId: string, threadId: string): string {
  return `${draftKeyPrefix(userId)}${encodeURIComponent(threadId)}`;
}

const DRAFTS_CLEARED = 'agents:composer-drafts-cleared';

/**
 * Forget an account's unsent drafts as it signs out. This browser keeps them
 * past the session otherwise, for whoever uses it next: each chat's draft,
 * the copy noted for a trip to GitHub, and the text a composer on screen holds.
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

function readDraft(storageKey: string | null): {
  value: string;
  revision: number;
  persisted: boolean;
} {
  if (!storageKey) return { value: '', revision: 0, persisted: false };
  try {
    const raw = localStorage.getItem(storageKey);
    const draft: unknown = raw ? JSON.parse(raw) : null;
    if (
      draft &&
      typeof draft === 'object' &&
      'version' in draft &&
      draft.version === 1 &&
      'value' in draft &&
      typeof draft.value === 'string' &&
      'revision' in draft &&
      typeof draft.revision === 'number' &&
      Number.isSafeInteger(draft.revision) &&
      draft.revision >= 0
    ) {
      return { value: draft.value, revision: draft.revision, persisted: true };
    }
    return { value: '', revision: 0, persisted: true };
  } catch {
    return { value: '', revision: 0, persisted: false };
  }
}

function persist(entry: DraftEntry): void {
  if (!entry.storageKey) return;
  try {
    // Keep the revision even when empty: an older request must not clear a new
    // draft that happens to have the same text after this composer remounts.
    localStorage.setItem(
      entry.storageKey,
      JSON.stringify({
        version: 1,
        value: entry.snapshot.value,
        revision: entry.snapshot.revision,
      }),
    );
    entry.persisted = true;
  } catch {
    entry.persisted = false;
  }
}

/**
 * Change an account's stored draft for one chat from outside its composer, as
 * the next revision, for the composer that opens it next to read. `update`
 * gets the stored text, or '' when there is none.
 */
export function updateStoredComposerDraft(
  userId: string,
  threadId: string,
  update: (value: string) => string,
): void {
  const storageKey = composerDraftStorageKey(userId, threadId);
  const stored = readDraft(storageKey);
  persist({
    storageKey,
    snapshot: { scope: storageKey, value: update(stored.value), revision: stored.revision + 1 },
    persisted: stored.persisted,
    // Written from outside any composer, so no send of its is out.
    held: null,
  });
}

/**
 * The mounted composers. A composer left while its send was out is not the
 * one on screen when that send answers: the chat opened again read the draft
 * before the answer, so the one that sent tells these that it went.
 */
const mountedComposers = new Set<
  (sent: ComposerDraftSnapshot, cleared: ComposerDraftSnapshot) => void
>();

interface ComposerDraftOptions {
  userId?: string;
  threadId: string;
  /**
   * For a caller that keeps its own copy of the text: the draft it shows is
   * gone. It went with a send made by a composer that has since been left, or
   * its account signed out.
   */
  onSentElsewhere?: () => void;
}

/** Text only. Uploads keep their existing lifecycle outside the draft store. */
export function useComposerDraft(options: ComposerDraftOptions) {
  const draft = useComposerDraftStore(options);
  const value = useComposerDraftValue(draft);
  const { setValue, capture, acknowledge } = draft;
  return { value, setValue, capture, acknowledge };
}

/**
 * The draft's current text, for the component that draws it.
 *
 * Each keystroke draws that component once, and nothing it runs after a
 * keystroke may set state again unless something changed. React counts a
 * commit that leaves another update waiting as a nested update and, after 50
 * in a row, refuses the next update with error #185 ("Maximum update depth
 * exceeded"). The React that Next.js ships with the app counts default
 * priority updates too, so effects that set state on every keystroke made
 * such a chain while a turn streamed, and the keystroke React refused
 * vanished from the box.
 */
export function useComposerDraftValue(draft: ComposerDraftStore): string {
  // Each change replaces the snapshot, so a new one is exactly a change.
  return useSyncExternalStore(draft.subscribe, draft.capture, draft.capture).value;
}

/**
 * A ref that binds a text box to the draft, with the box holding the text
 * while the owner types; `forward` also receives the box.
 *
 * The box is not given a controlled `value`. After each input event React sets
 * a controlled box back to the value it last drew, so a keystroke it did not
 * draw was erased and the next one typed after it. Here the box keeps what was
 * typed and its `onChange` writes it to the draft. Only a change made elsewhere,
 * such as a send, a rewrite, a command, or a draft restored or cleared, is
 * written into the box, when the draft changes.
 */
export function useDraftTextBox(
  draft: ComposerDraftStore,
  forward?: MutableRefObject<HTMLTextAreaElement | null>,
): (element: HTMLTextAreaElement | null) => void {
  const box = useRef<HTMLTextAreaElement | null>(null);
  const show = useCallback(() => {
    const element = box.current;
    const { value } = draft.capture();
    // Typing leaves the two equal, so this never touches a box being typed
    // in, or text an input method is still composing.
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

/**
 * `useComposerDraft` without the text: its owner is not drawn again on every
 * keystroke. The composer that shows the text subscribes to it instead.
 */
export function useComposerDraftStore({
  userId,
  threadId,
  onSentElsewhere,
}: ComposerDraftOptions): ComposerDraftStore {
  const entries = useRef(new Map<string, DraftEntry>());
  const listeners = useRef(new Set<() => void>());
  // Redraws what shows the text — the subscribers — and nothing else.
  const rerender = useCallback(() => {
    for (const listener of [...listeners.current]) listener();
  }, []);
  const subscribe = useCallback((onChange: () => void) => {
    listeners.current.add(onChange);
    return () => {
      listeners.current.delete(onChange);
    };
  }, []);
  const storageKey = userId ? composerDraftStorageKey(userId, threadId) : null;
  const scope = storageKey ?? `anonymous:${encodeURIComponent(threadId)}`;
  const activeScope = useRef(scope);
  activeScope.current = scope;
  const mounted = useRef(false);
  const onSentElsewhereRef = useRef(onSentElsewhere);
  onSentElsewhereRef.current = onSentElsewhere;

  useEffect(() => {
    // Still holding exactly what was sent, this copy is that message rather
    // than a new draft, and showing it would offer the message a second time.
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
      onSentElsewhereRef.current?.();
    };
    mounted.current = true;
    mountedComposers.add(clearIfSent);
    // A send this composer shows may have answered after the render that read
    // the draft and before it listened here: storage then holds a newer one.
    const current = entries.current.get(activeScope.current);
    if (current?.storageKey) {
      const saved = readDraft(current.storageKey);
      if (saved.persisted && saved.revision > current.snapshot.revision) {
        const sentElsewhere = saved.value === '' && current.snapshot.value !== '';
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
    // The account signed out and its saved drafts are gone. The copies held
    // here go too, so a composer still on screen neither shows nor saves one.
    const forget = (event: Event) => {
      const { detail } = event as CustomEvent<unknown>;
      if (typeof detail !== 'string') return;
      const prefix = draftKeyPrefix(detail);
      let shown = false;
      for (const entry of entries.current.values()) {
        if (!entry.storageKey?.startsWith(prefix)) continue;
        const { scope, revision } = entry.snapshot;
        entry.snapshot = { scope, value: '', revision: revision + 1 };
        if (scope === activeScope.current) shown = true;
      }
      if (!shown) return;
      rerender();
      onSentElsewhereRef.current?.();
    };
    window.addEventListener(DRAFTS_CLEARED, forget);
    return () => window.removeEventListener(DRAFTS_CLEARED, forget);
  }, [rerender]);

  if (!entries.current.has(scope)) {
    const saved = readDraft(storageKey);
    entries.current.set(scope, {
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

  // The ref also sees typing and functional updates in the same event, before
  // React has committed another render.
  const capture = useCallback(
    (): ComposerDraftSnapshot => entries.current.get(scope)!.snapshot,
    [scope],
  );

  const acknowledge = useCallback(
    (sent: ComposerDraftSnapshot) => {
      const current = entries.current.get(sent.scope);
      const unchanged = unchangedSince(current, sent);
      if (current?.held === sent) current.held = null;
      if (!current || !unchanged) return;

      if (current.persisted && current.storageKey) {
        const saved = readDraft(current.storageKey);
        // Another mounted composer or browser tab may have edited this draft
        // while the request was in flight. Its stored revision wins.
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
      if (!mounted.current) {
        for (const composer of [...mountedComposers]) composer(sent, current.snapshot);
      }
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
      const typed = current.snapshot.value;
      current.snapshot = {
        scope: sent.scope,
        value: typed.trim() ? `${sent.value}\n\n${typed}` : sent.value,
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
