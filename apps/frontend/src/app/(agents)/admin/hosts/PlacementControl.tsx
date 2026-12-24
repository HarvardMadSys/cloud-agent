'use client';

// Where new sandboxes go: automatic, or one server the admin picks. Existing
// sandboxes stay where they are.

import { FIELD_LABEL } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';
import type { AgentRunnerHost } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';

import { HeadingAbout } from '../console';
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
  onPin: (host: string | null) => void;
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
    <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
      <HeadingAbout
        name="New sandbox location"
        about="Every new sandbox goes there. Existing sandboxes stay on their server."
      >
        <label htmlFor="server-placement" className={FIELD_LABEL}>
          New sandbox location
        </label>
      </HeadingAbout>
      <Select
        id="server-placement"
        disabled={busy || !loaded}
        value={activeHost ? (selectionUnavailable ? '__unavailable__' : activeHost) : ''}
        onValueChange={(next) => onPin(next || null)}
        className="ui-input w-full sm:w-auto sm:min-w-56"
        options={[
          { value: '', label: 'Automatic — available servers' },
          ...(selectionUnavailable ? [UNAVAILABLE_PLACEMENT] : []),
          ...availableHosts.map((host) => ({
            value: host.host,
            label: placementLabel(host.host, servers, computeInventory),
          })),
        ]}
      />
      {selectionUnavailable && (
        <div role="alert" className="basis-full text-sm text-status-warning">
          The selected server cannot accept new chats.
          <button
            type="button"
            aria-disabled={busy}
            onClick={() => onPin(null)}
            className="ml-2 underline ui-button-held"
          >
            Clear unavailable selection
          </button>
        </div>
      )}
    </div>
  );
}
