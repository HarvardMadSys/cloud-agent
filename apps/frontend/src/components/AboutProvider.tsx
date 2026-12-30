'use client';

import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentType,
  type ReactNode,
  type RefObject,
} from 'react';
import type { AboutDialogProps } from '@/components/AboutDialog';

type DialogComponent = ComponentType<AboutDialogProps>;

type About = {
  open: (dialog: DialogComponent) => void;
  /** Adds an account menu's button to those About can give focus back to. */
  register: (trigger: RefObject<HTMLElement>) => () => void;
};

const AboutContext = createContext<About | null>(null);

/**
 * The app shell's one About. The account menu brings the dialog, so that a page
 * does not load it before. It is held above the task list and the header,
 * so it stays open when the account menu that opened it unmounts: the task
 * list folds when a run's sandbox starts, and on a phone's width it goes back
 * under the page. Its clicks do not pass through the task list either, whose
 * link handler closes it there. Closing About gives focus to
 * whichever account menu button is on the page by then.
 */
export function AboutProvider({ children }: { children: ReactNode }) {
  const [Dialog, setDialog] = useState<DialogComponent | null>(null);
  const triggers = useRef(new Set<RefObject<HTMLElement>>());
  const about = useMemo<About>(
    () => ({
      open: (dialog) => setDialog(() => dialog),
      register: (trigger) => {
        triggers.current.add(trigger);
        return () => {
          triggers.current.delete(trigger);
        };
      },
    }),
    [],
  );
  const returnFocus = useMemo<RefObject<HTMLElement>>(
    () => ({
      get current() {
        // The newest first: a phone's open list lies beside a page whose bar has one too.
        for (const trigger of [...triggers.current].reverse())
          if (trigger.current?.isConnected) return trigger.current;
        return null;
      },
    }),
    [],
  );
  return (
    <AboutContext.Provider value={about}>
      {children}
      {Dialog ? <Dialog onClose={() => setDialog(null)} returnFocus={returnFocus} /> : null}
    </AboutContext.Provider>
  );
}

/**
 * Opens the shell's About with the dialog given. While `trigger` is on the page,
 * closing About gives focus back to it. Must be inside an {@link AboutProvider}.
 */
export function useOpenAbout(trigger: RefObject<HTMLElement>): About['open'] {
  const about = useContext(AboutContext);
  if (!about) throw new Error('useOpenAbout needs an AboutProvider');
  const { register } = about;
  useEffect(() => register(trigger), [register, trigger]);
  return about.open;
}
