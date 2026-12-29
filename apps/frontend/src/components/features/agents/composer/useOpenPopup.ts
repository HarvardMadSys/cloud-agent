import { useCallback, useState } from 'react';
import type { PreTaskSignInTarget } from '../workspace/PreTaskSignInDialog';

type PlainPopup =
  | 'settings'
  | 'environment'
  | 'skills'
  | 'plugins'
  | 'createProject'
  | 'createRepository';

type Popup =
  | { name: PlainPopup }
  /** `fromTask`: Enter asked for a repository, so the choice hands the caret back to the task. */
  | { name: 'repository'; fromTask: boolean }
  | { name: 'signIn'; target: PreTaskSignInTarget };

type PopupName = Popup['name'];

/** Which popup of New task is open: a panel at its button or a dialog, one at a time. */
export function useOpenPopup() {
  const [popup, setPopup] = useState<Popup | null>(null);
  /** Opens it in place of the one that is open. */
  const open = useCallback(
    (next: Popup | PlainPopup) => setPopup(typeof next === 'string' ? { name: next } : next),
    [],
  );
  /**
   * Closes the popup of this name. Another one stays: a panel also asks to close as the dialog
   * opened after it takes the focus.
   */
  const close = useCallback(
    (name: PopupName) => setPopup((current) => (current?.name === name ? null : current)),
    [],
  );
  /** The page itself asks where to run the task, and not over a popup the reader opened. */
  const askForRepository = useCallback(
    () => setPopup((current) => current ?? { name: 'repository', fromTask: true }),
    [],
  );
  return {
    isOpen: (name: PopupName) => popup?.name === name,
    open,
    close,
    askForRepository,
    repositoryFromTask: popup?.name === 'repository' && popup.fromTask,
    signInTarget: popup?.name === 'signIn' ? popup.target : null,
  };
}

export type OpenPopup = ReturnType<typeof useOpenPopup>;
