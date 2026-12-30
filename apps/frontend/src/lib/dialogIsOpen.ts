/** Whether a dialog takes the keys. One left open in a workspace that is hidden does not. */
export const dialogIsOpen = () =>
  [...document.querySelectorAll('[aria-modal="true"], dialog[open]')].some(
    (dialog) => !dialog.closest('[hidden], [aria-hidden="true"]'),
  );
