'use client';

// What the reader opened or closed in the transcript. The level only sets the default, so a choice
// outlives a change of level, new steps, and the row being folded into a line and drawn again.

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
  useSyncExternalStore,
  type ReactNode,
} from 'react';

interface Choice {
  open: boolean;
  /** The drawn row the reader pressed. */
  by: object;
}

/** The choices by row. One row may be drawn in two places, and both follow its choice. */
class RowChoices {
  private readonly choices = new Map<string, Choice>();
  private readonly listeners = new Map<string, Set<() => void>>();
  /** The rows a group does not fold. */
  readonly kept = new Set<string>();

  get(key: string): Choice | undefined {
    return this.choices.get(key);
  }

  set(key: string, choice: Choice): void {
    this.choices.set(key, choice);
    this.listeners.get(key)?.forEach((listener) => listener());
  }

  subscribe(key: string, listener: () => void): () => void {
    const listeners = this.listeners.get(key) ?? new Set();
    this.listeners.set(key, listeners.add(listener));
    return () => {
      listeners.delete(listener);
      if (listeners.size === 0) this.listeners.delete(key);
    };
  }
}

const RowDisclosures = createContext<RowChoices | null>(null);

/** Holds the choices of one conversation. */
export function RowDisclosureProvider({ children }: { children: ReactNode }) {
  const [choices] = useState(() => new RowChoices());
  return <RowDisclosures.Provider value={choices}>{children}</RowDisclosures.Provider>;
}

export interface RowDisclosure {
  open: boolean;
  setOpen: (open: boolean) => void;
  /** The reader opened it here with a press, so what it shows arrives (`ui-arrive`). */
  arrive: boolean;
}

/**
 * The rows the reader has been in while a group drew them all: more steps do not fold those away.
 * Nothing is drawn anew when one is added, since only the next steps can fold it.
 */
export function useKeptRows(): Set<string> {
  const shared = useContext(RowDisclosures);
  const [own] = useState(() => new Set<string>());
  return shared?.kept ?? own;
}

/** Without a provider the row keeps its own choice. */
export function useRowDisclosure(key: string, openByDefault: boolean): RowDisclosure {
  const shared = useContext(RowDisclosures);
  const [own] = useState(() => new RowChoices());
  const [here] = useState(() => ({}));
  const choices = shared ?? own;
  const subscribe = useCallback(
    (listener: () => void) => choices.subscribe(key, listener),
    [choices, key],
  );
  const read = () => choices.get(key);
  const choice = useSyncExternalStore(subscribe, read, read);
  const open = choice?.open ?? openByDefault;
  const arrive = open && choice?.by === here;
  const setOpen = useCallback(
    (next: boolean) => choices.set(key, { open: next, by: here }),
    [choices, key, here],
  );
  return useMemo(() => ({ open, setOpen, arrive }), [open, setOpen, arrive]);
}
