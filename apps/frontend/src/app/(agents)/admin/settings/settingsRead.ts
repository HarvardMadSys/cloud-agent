import '@testing-library/jest-dom/vitest';
import { waitFor } from '@testing-library/react';
import { expect } from 'vitest';

/**
 * Done once the settings page shows the settings it read. Until then it has the tabs every
 * deployment has, so finding one of those does not tell.
 */
export async function settingsRead(): Promise<void> {
  await waitFor(() =>
    expect(document.querySelector('[id^="application-setting-"]')).toBeInTheDocument(),
  );
}
