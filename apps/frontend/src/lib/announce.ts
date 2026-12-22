/**
 * Says something once to a screen reader, for a change shown only by an icon.
 * One live region serves the whole page: one beside every message's Copy would
 * give a long transcript hundreds of them.
 */
let region: HTMLElement | null = null;
let pending: ReturnType<typeof setTimeout> | undefined;

/** Long enough for the emptied region to be noticed, so the same words are read again. */
const REPEAT_MS = 50;

export function announce(text: string): void {
  // An open dialog makes the rest of the page inert, live regions included.
  const dialogs = document.querySelectorAll('[aria-modal="true"]:not([inert] *, [inert])');
  const host = dialogs[dialogs.length - 1] ?? document.body;
  if (!region) {
    region = document.createElement('div');
    region.setAttribute('role', 'status');
    region.setAttribute('aria-live', 'polite');
    region.className = 'sr-only';
  }
  if (region.parentElement !== host) host.append(region);
  region.textContent = '';
  clearTimeout(pending);
  pending = setTimeout(() => {
    if (region) region.textContent = text;
  }, REPEAT_MS);
}
