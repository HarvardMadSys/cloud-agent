'use client';

// Where new sandboxes go: automatic, or one server the admin picks. Existing
// sandboxes stay where they are.

import { Select } from '@/components/ui/Select';
import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';

import { placementLabel, UNAVAILABLE_PLACEMENT } from './format';

interface PlacementControlProps {
  busy: boolean;
  /** False until the pool has been read. */
  loaded: boolean;
  /** The server new chats are pinned to, or null for automatic placement. */
  activeHost: string | null;
  /** The pinned server cannot take new chats now. */
  selectionUnavailable: boolean;
  /** The servers that can take new chats now. */
  availableHosts: AgentRunnerHost[];
  /** Every server by its physical name, for the option labels. */
  servers: { name: string; members: { host: string }[] }[];
  computeInventory: ComputeServerSnapshot | null;
  onPin: (host: string | null) => Promise<void>;
}

export default function PlacementControl({
  busy,
  loaded,
  activeHost,
  selectionUnavailable,
  availableHosts,
  servers,
  computeInventory,
  onPin,
}: PlacementControlProps) {
  return (
    <div className="mb-4 rounded-2xl border border-border bg-surface p-4 shadow-subtle sm:p-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <label htmlFor="server-placement" className="text-sm font-semibold text-foreground">
          New sandbox location
        </label>
        <Select
          id="server-placement"
          disabled={busy || !loaded}
          value={activeHost ? (selectionUnavailable ? '__unavailable__' : activeHost) : ''}
          onValueChange={(next) => void onPin(next || null)}
          className="ui-input min-h-11 w-full sm:w-auto sm:min-w-64"
          options={[
            { value: '', label: 'Automatic — available servers' },
            ...(selectionUnavailable ? [UNAVAILABLE_PLACEMENT] : []),
            ...availableHosts.map((host) => ({
              value: host.host,
              label: placementLabel(host.host, servers, computeInventory),
            })),
          ]}
        />
      </div>
      <p className="mt-3 text-sm leading-6 text-secondary">
        All new sandboxes use this location. Existing sandboxes stay on their current server.
      </p>
      {selectionUnavailable && (
        <div role="alert" className="mt-3 text-sm text-amber-700 dark:text-amber-300">
          The selected server cannot accept new chats.
          <button
            type="button"
            disabled={busy}
            onClick={() => void onPin(null)}
            className="ml-2 underline"
          >
            Clear unavailable selection
          </button>
        </div>
      )}
    </div>
  );
}
