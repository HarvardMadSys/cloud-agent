/** Gives the control of the setting `id` (`idOf`) the focus, where its row is on the page. */
export function focusSetting(id: string) {
  const row = document.querySelector(`[data-setting="${CSS.escape(id)}"]`);
  row?.querySelector('label')?.control?.focus({ preventScroll: true });
}

/**
 * For the button of a message, which goes with it: gives the setting `id` the focus, unless the
 * reader has taken it somewhere else since.
 */
export function focusAfterToast(id: string): () => void {
  const pressed = document.activeElement;
  return () => {
    const { activeElement } = document;
    if (activeElement === document.body || activeElement === pressed) focusSetting(id);
  };
}
