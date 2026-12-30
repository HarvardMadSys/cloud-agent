'use client';

import { ConsoleNotice } from './AdminNoticePlace';
import { useAdminSetup } from './adminReads';

export function AdminSetupNotice() {
  // Undefined when the read failed, which gives no basis to say that settings are missing.
  const setup = useAdminSetup();
  if (!setup?.required) return null;
  const features = setup.groups.filter((group) => group.needs_setup).map((group) => group.label);
  return (
    <ConsoleNotice
      tone="setup"
      text={`Administrator setup required${features.length > 0 ? `: ${features.join(', ')}.` : '.'}`}
      href="/admin/settings?show=setup"
      action="Complete missing settings"
    />
  );
}
