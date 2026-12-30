import { subjectAt } from './subjects';

// The settings on screen move between their addresses themselves, so that what is not saved stays
// and the setting in an address is shown again. What is drawn outside them asks for a move here.

type Move = (href: string) => void;
let move: Move | null = null;

/** While the settings are on screen. Returns what takes it back. */
export function provideSettingsMove(go: Move) {
  move = go;
  return () => {
    if (move === go) move = null;
  };
}

/** Whether the page on screen has gone to `href` itself. */
export function moveInSettings(href: string): boolean {
  const { pathname } = new URL(href, window.location.href);
  if (!move || subjectAt(pathname) === undefined) return false;
  move(href);
  return true;
}
