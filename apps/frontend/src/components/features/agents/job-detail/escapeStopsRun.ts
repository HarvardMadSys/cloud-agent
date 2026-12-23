import { isComposingText, isFreshEscape, KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';

/**
 * Marks the conversation's message box, where Escape stops the running turn while the box is
 * empty.
 */
const ESCAPE_STOPS_RUN_ATTRIBUTE = 'data-escape-stops-run';

/** `staged` counts attachments, which are a draft as much as text is. */
export function escapeStopsRunMark(staged: number): { [ESCAPE_STOPS_RUN_ATTRIBUTE]?: '' } {
  return staged === 0 ? { [ESCAPE_STOPS_RUN_ATTRIBUTE]: '' } : {};
}

/**
 * Whether an Escape pressed in a field belongs to the page. A key that ends an IME composition
 * stays the field's.
 */
export function isEmptyMessageBoxEscape(event: KeyboardEvent): boolean {
  const target = event.target;
  return (
    target instanceof HTMLTextAreaElement &&
    target.hasAttribute(ESCAPE_STOPS_RUN_ATTRIBUTE) &&
    target.value === '' &&
    !isComposingText(event)
  );
}

/**
 * Whether an Escape is the page's, which stops the running turn. A field keeps its own, except the
 * empty message box, where the key has nothing to edit. The open mobile task list hides the
 * conversation, and Escape must not stop a run the owner cannot see.
 */
export function isPageEscape(event: KeyboardEvent): boolean {
  const target = event.target instanceof Element ? event.target : null;
  return (
    isFreshEscape(event) &&
    (!target?.closest(KEYBOARD_INPUT_SELECTOR) || isEmptyMessageBoxEscape(event)) &&
    !document.getElementById('agents-workspace')?.hidden
  );
}
