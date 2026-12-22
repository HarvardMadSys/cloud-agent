import { fireEvent } from '@testing-library/react';

/** Presses the page behind the dialog on top. */
export function pressOutsideDialog(): void {
  const scrims = document.querySelectorAll('[data-dialog-scrim]');
  const scrim = scrims[scrims.length - 1]!;
  fireEvent.pointerDown(scrim);
  fireEvent.click(scrim);
}
