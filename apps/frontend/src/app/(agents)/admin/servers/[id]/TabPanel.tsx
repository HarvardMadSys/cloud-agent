import type { ReactNode } from 'react';

/** What is typed in a tab is kept while another is shown. */
export function TabPanel({ shown, children }: { shown: boolean; children: ReactNode }) {
  return (
    <div hidden={!shown} className="flex flex-col gap-6 [&[hidden]]:hidden">
      {children}
    </div>
  );
}
