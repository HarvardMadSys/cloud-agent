/** Gives the control of the setting `id` (`idOf`) the focus. False where its row is not shown. */
export function focusSetting(id: string): boolean {
  const row = document.querySelector(`[data-setting="${CSS.escape(id)}"]`);
  const control = row?.closest('[hidden]') ? null : row?.querySelector('label')?.control;
  control?.focus({ preventScroll: true });
  return Boolean(control);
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
