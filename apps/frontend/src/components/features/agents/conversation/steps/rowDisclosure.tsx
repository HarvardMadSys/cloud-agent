'use client';

// What the reader opened or closed in the transcript. The level only sets the default, so a choice
// outlives a change of level, new steps, and the row being folded into a line and drawn again.

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';

const RowDisclosures = createContext<Map<string, boolean> | null>(null);

/** Holds the choices of one conversation. */
export function RowDisclosureProvider({ children }: { children: ReactNode }) {
  const choices = useRef(new Map<string, boolean>());
  return <RowDisclosures.Provider value={choices.current}>{children}</RowDisclosures.Provider>;
}

export interface RowDisclosure {
  open: boolean;
  setOpen: (open: boolean) => void;
  /** The reader opened it here with a press, so what it shows arrives (`ui-arrive`). */
  arrive: boolean;
}

export function useRowDisclosure(key: string, openByDefault: boolean): RowDisclosure {
  const choices = useContext(RowDisclosures);
  const [local, setLocal] = useState<{ key: string; open: boolean; pressed: boolean } | null>(null);
  const current = local?.key === key ? local : null;
  const open = current?.open ?? choices?.get(key) ?? openByDefault;
  const setOpen = useCallback(
    (next: boolean) => {
      choices?.set(key, next);
      setLocal({ key, open: next, pressed: true });
    },
    [choices, key],
  );
  const arrive = open && current?.pressed === true;
  return useMemo(() => ({ open, setOpen, arrive }), [open, setOpen, arrive]);
}
