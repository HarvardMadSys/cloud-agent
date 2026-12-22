'use client';

import Link from 'next/link';

import { useAdminSetup } from './adminReads';

export function AdminSetupNotice() {
  // Undefined when the read failed, which gives no basis to say that settings are missing.
  const setup = useAdminSetup();
  if (!setup?.required) return null;
  const features = setup.groups.filter((group) => group.needs_setup).map((group) => group.label);
  return (
    <div
      role="status"
      lang="en"
      className="mt-4 flex items-start gap-3 rounded-2xl border border-amber-200 bg-amber-50 px-4 py-3.5 text-sm leading-6 text-amber-950 shadow-subtle dark:border-amber-800 dark:bg-amber-950/30 dark:text-amber-100"
    >
      <span
        aria-hidden
        className="mt-2 h-2 w-2 shrink-0 rounded-full bg-amber-500 dark:bg-amber-300"
      />
      <p>
        Administrator setup required{features.length > 0 ? `: ${features.join(', ')}.` : '.'}{' '}
        <Link href="/admin/settings" className="font-semibold underline underline-offset-2">
          Complete missing settings
        </Link>
      </p>
    </div>
  );
}
