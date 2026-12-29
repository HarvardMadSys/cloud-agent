import type { ReactNode } from 'react';

/** What a turn no host has taken yet is waiting for. */
export function WaitingLine({ children }: { children: ReactNode }) {
  return (
    <div className="flex items-center gap-2 py-1 text-[13px] text-secondary">
      <span className="h-2 w-2 animate-pulse rounded-full bg-gray-400 dark:bg-gray-600" />
      {children}
    </div>
  );
}
