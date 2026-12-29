import { subjectAt } from './subjects';

// The settings on screen move between their addresses themselves, so that what is not saved stays
// and the setting in an address is shown again. What is drawn outside them asks for a move here.

type Move = (href: string) => void;
let move: Move | null = null;

/** While the settings are on screen. Returns what takes it back. */
export function provideSettingsMove(go: Move): () => void {
  move = go;
  return () => {
    if (move === go) move = null;
  };
}

/** Whether the settings are on screen and have gone to `href`, one of their own addresses. */
export function moveInSettings(href: string): boolean {
  if (!move || subjectAt(new URL(href, window.location.href).pathname) === undefined) return false;
  move(href);
  return true;
}
