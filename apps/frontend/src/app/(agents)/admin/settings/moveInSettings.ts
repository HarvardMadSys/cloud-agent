import { subjectAt } from './subjects';

// The settings on screen move between their addresses themselves, so that what is not saved stays
// and the setting in an address is shown again. What is drawn outside them asks for a move here.
// Server setup does it for the addresses of its own fields.

interface Mover {
  /** Whether it goes to this address itself. */
  takes: (to: URL) => boolean;
  go: (href: string) => void;
}
let mover: Mover | null = null;

const isOfSettings = ({ pathname }: URL) => subjectAt(pathname) !== undefined;

/** While the page is on screen. Returns what takes it back. */
export function provideSettingsMove(go: Mover['go'], takes: Mover['takes'] = isOfSettings) {
  const mine = { go, takes };
  mover = mine;
  return () => {
    if (mover === mine) mover = null;
  };
}

/** Whether the page on screen has gone to `href` itself. */
export function moveInSettings(href: string): boolean {
  if (!mover?.takes(new URL(href, window.location.href))) return false;
  mover.go(href);
  return true;
}
