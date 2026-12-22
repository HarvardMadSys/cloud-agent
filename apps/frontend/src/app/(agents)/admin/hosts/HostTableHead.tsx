'use client';

// The host table's column headings, shared by the table and its loading
// placeholder so the two keep the same columns, and the note above the table
// when a refresh fails.

import { Time } from '../shared';

/** Said above the table while it shows an older read, with when that read was. */
export function StaleReadNote({ observedAt }: { observedAt: string | null | undefined }) {
  return (
    <p aria-live="polite" className="mt-3 text-xs text-status-warning">
      Refresh failed — showing the last successful read
      {observedAt && (
        <>
          {' from '}
          <Time value={observedAt} />
        </>
      )}
      .
    </p>
  );
}

export function HostTableHead({ className }: { className: string }) {
  return (
    <thead className={className}>
      <tr>
        <th className="px-6 py-3 font-medium">Server</th>
        <th className="px-3 py-3 font-medium">Status</th>
        <th className="px-3 py-3 font-medium whitespace-nowrap">Execution slots</th>
        <th className="px-3 py-3 font-medium">CPU</th>
        <th className="px-3 py-3 font-medium">Memory</th>
        <th className="px-3 py-3 font-medium">Storage</th>
        <th className="px-3 py-3 font-medium whitespace-nowrap">Sandboxes</th>
        <th className="px-6 py-3 text-right font-medium">Actions</th>
      </tr>
    </thead>
  );
}

/** Two placeholder rows in the table's own shape, not a spinner over it. */
export function TableSkeleton() {
  return (
    <div className="mt-4 overflow-hidden border-y border-border">
      <table className="min-w-[1120px] w-full text-left text-sm">
        <HostTableHead className="border-b border-border text-xs text-muted" />
        <tbody aria-hidden className="divide-y divide-border">
          {[0, 1].map((row) => (
            <tr key={row}>
              <td className="px-6 py-4">
                <div className="h-4 w-28 animate-pulse rounded bg-surface-muted" />
              </td>
              <td className="px-3 py-4">
                <div className="h-5 w-16 animate-pulse rounded-full bg-surface-muted" />
              </td>
              {[0, 1, 2, 3, 4, 5].map((cell) => (
                <td key={cell} className="px-3 py-4">
                  <div className="h-4 w-20 animate-pulse rounded bg-surface-muted" />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="sr-only">Loading servers</p>
    </div>
  );
}
