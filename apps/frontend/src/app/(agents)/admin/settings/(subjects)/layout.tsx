import type { ReactNode } from 'react';

import { SettingsPages } from '../SettingsPages';

/**
 * Every subject is drawn here, from its address, so that a move between two of them loses no change
 * that is not saved. Creating the GitHub App is a page beside them.
 */
export default function SettingsLayout({ children }: { children: ReactNode }) {
  return (
    <>
      <SettingsPages />
      {children}
    </>
  );
}
