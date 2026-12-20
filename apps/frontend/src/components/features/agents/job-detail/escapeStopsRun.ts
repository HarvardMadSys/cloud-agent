/**
 * Marks the conversation's message box, where Escape stops the running turn
 * while the box is empty. Fields otherwise keep Escape for themselves.
 */
export const ESCAPE_STOPS_RUN_ATTRIBUTE = 'data-escape-stops-run';

/**
 * Whether an Escape pressed in a field belongs to the page: in the message box
 * while it is empty, where Escape has nothing to edit. A key that ends an IME
 * composition stays the field's.
 */
export function isEmptyMessageBoxEscape(event: KeyboardEvent): boolean {
  const target = event.target;
  return (
    target instanceof HTMLTextAreaElement &&
    target.hasAttribute(ESCAPE_STOPS_RUN_ATTRIBUTE) &&
    target.value === '' &&
    !event.isComposing &&
    event.keyCode !== 229
  );
}
