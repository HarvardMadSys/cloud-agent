'use client';

// What stands around a server's hosts: the headings of their table, its outline
// while they are read, and the note above it when a refresh fails.

import { Bone } from '@/components/ui/Bone';
import { RowsOutline } from '../outlines';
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

/** The columns' names, for a screen reader: on screen each cell says its own beside its value. */
export function HostTableHead() {
  return (
    <thead>
      <tr>
        <th>Server</th>
        <th>Status</th>
        <th>Execution slots</th>
        <th>CPU</th>
        <th>Memory</th>
        <th>Storage</th>
        <th>Sandboxes</th>
        <th>Actions</th>
      </tr>
    </thead>
  );
}

/** A host's outline, as `host-controls.module.css` draws one: its name over a row for each fact. */
export function TableSkeleton() {
  return (
    <div className="mt-4">
      <div aria-hidden>
        <div className="border-b border-border pb-2">
          <Bone className="my-2.5 h-3 w-28" />
        </div>
        <RowsOutline rows={6} row="h-[41px]" />
      </div>
      <p className="sr-only">Loading servers</p>
    </div>
  );
}
