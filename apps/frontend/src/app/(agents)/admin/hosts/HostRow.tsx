'use client';

// One host inside a server's panel: its name and details toggle as a row
// head, then its status, execution slots, CPU, memory, storage and retained
// sandboxes as fact rows, and its actions at the end. It is a table row, drawn
// flat by `host-controls.module.css`. The details band under an open row is
// drawn by `HostGroupRows`, from the history the page holds.

import type { AgentRunnerHost } from '@/lib/api/admin';
import { MAX_HOST_SLOTS, MIN_HOST_SLOTS } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { ErrorText } from '@/components/ui/ErrorText';

import hostStyles from './host-controls.module.css';
import {
  type HostGroupCapacity,
  concurrencyFacts,
  cpuCell,
  executionSlotsCell,
  memoryCell,
  storageCell,
} from './capacity';
import { CapabilityCell, RowToggle, StatusBadge } from './hostCells';
import { reasonLabel } from './sandboxCapacity';
import { countOf } from '../shared';

interface HostRowProps {
  /** The physical server name the row stands for. */
  name: string;
  /** The enrollment that takes new work for this server. */
  host: AgentRunnerHost;
  facts: HostGroupCapacity;
  open: boolean;
  /** The id of the details band the toggle opens. */
  panelId: string;
  computeInventory: ComputeServerSnapshot | null;
  busy: boolean;
  onToggle: () => void;
  onSlots: (host: string, slots: number) => void;
  onUndrain: () => void;
  onRemove: () => void;
}

export default function HostRow({
  name,
  host,
  facts,
  open,
  panelId,
  computeInventory,
  busy,
  onToggle,
  onSlots,
  onUndrain,
  onRemove,
}: HostRowProps) {
  return (
    <tr
      className={hostStyles.hostRow}
      onClick={(event) => {
        // Buttons inside the row keep their own meaning; a
        // row click is a convenience for the toggle, not a
        // second way to press Remove.
        if ((event.target as HTMLElement).closest('button, a, select, input')) {
          return;
        }
        onToggle();
      }}
    >
      <th scope="row" aria-label={name} className="text-left font-semibold text-foreground">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <span className="leading-6">{name}</span>
          {/* The row header keeps the server's own name:
                the toggle speaks for itself inside it, so a
                reader asking "which machine is this row?"
                is not answered with a button's label. */}
          <RowToggle open={open} name={name} panelId={panelId} onClick={onToggle} />
        </div>
      </th>
      <StatusCell host={host} facts={facts} />
      <SlotsCell
        name={name}
        host={host}
        facts={facts}
        computeInventory={computeInventory}
        busy={busy}
        onSlots={onSlots}
      />
      <td data-label="CPU">
        <CapabilityCell
          className={hostStyles.value}
          cell={cpuCell(facts.capacity)}
          muted={facts.stale}
          meter={facts.capacity?.cpu_percent ?? null}
        />
      </td>
      <td data-label="Memory">
        <CapabilityCell
          className={hostStyles.value}
          cell={memoryCell(facts.capacity)}
          muted={facts.stale}
          meter={facts.capacity?.memory_used_percent ?? null}
        />
      </td>
      <td data-label="Storage">
        <div className={hostStyles.value}>
          <CapabilityCell
            cell={storageCell(facts.capacity)}
            muted={facts.stale}
            meter={facts.capacity?.storage_used_percent ?? null}
          />
          {/* A recommendation, not a refusal: this host takes
              untrusted work and gives each new sandbox an
              unbounded writable layer on the disk above. */}
          {host.untrusted_without_disk_quota && (
            <span
              role="status"
              title="This server runs untrusted sandboxes with no container disk quota, so one sandbox can fill the disk the others write to. Set Container disk above 0 (needs Docker overlay2 on XFS with project quotas)."
              className="mt-1 block text-xs font-medium text-status-warning"
            >
              No container disk quota
            </span>
          )}
        </div>
      </td>
      <SandboxesCell facts={facts} />
      <ActionsCell host={host} busy={busy} onUndrain={onUndrain} onRemove={onRemove} />
    </tr>
  );
}

// What a removal waits for. Unmovable sandboxes hold a moving one until it is removed again.
function removalProgress(host: AgentRunnerHost): string {
  const work = `${countOf(host.slots_used, 'turn or environment run', 'turns or environment runs')} left`;
  if (!host.removal_moves_out) return work;
  const progress = `Moving out: ${countOf(host.sandboxes_left ?? 0, 'sandbox', 'sandboxes')}, ${work}`;
  const unmovable = host.sandboxes_unmovable ?? 0;
  if (unmovable === 0) return progress;
  return host.removal_leaves_unmoved
    ? `${progress}; ${unmovable} cannot move and stay`
    : `${progress}; ${unmovable} cannot move, remove again to leave them`;
}

function StatusCell({ host, facts }: { host: AgentRunnerHost; facts: HostGroupCapacity }) {
  return (
    <td data-label="Status">
      <div className={hostStyles.value}>
        <StatusBadge host={host} />
        {host.removal_pending && (
          <span className="mt-1 block text-xs text-secondary">{removalProgress(host)}</span>
        )}
        {facts.stale && (
          <span className="mt-1 block text-xs font-medium text-status-warning">Capacity stale</span>
        )}
      </div>
    </td>
  );
}

function SlotsCell({
  name,
  host,
  facts,
  computeInventory,
  busy,
  onSlots,
}: {
  name: string;
  host: AgentRunnerHost;
  facts: HostGroupCapacity;
  computeInventory: ComputeServerSnapshot | null;
  busy: boolean;
  onSlots: (host: string, slots: number) => void;
}) {
  const concurrency = concurrencyFacts(host);
  const allocationId = computeInventory?.hosts.find(
    (item) => item.host === host.host,
  )?.allocation_id;
  const autoscalingManaged =
    computeInventory?.allocations
      .find((allocation) => allocation.id === allocationId)
      ?.blocked_reasons.some((reason) => reason.code === 'autoscaling_managed') ?? false;
  return (
    <td data-label="Concurrent turns">
      <div className={hostStyles.value}>
        <CapabilityCell cell={executionSlotsCell(host)} muted={facts.stale} />
        {/* The control sits under the number it changes.
              It asks for a limit, not a fleet size: the host
              starts a process per turn as it claims one, so
              the input is bounded only by the protocol's
              floor and a typo guard, and no machine capacity
              is implied by either.

              The field is uncontrolled and re-keyed on the
              saved value, so a poll landing mid-edit does not
              overwrite what the operator is typing, and a
              saved change does replace it.

              Saving is not applying, and the cell's own note
              says which happened — "applying 8" until the
              host confirms, "not applied" for an offline
              host — with the longer reason on hover.
              Nothing else is written under the
              field: the number is the host's number, and an
              operator who wants a different one types it. */}
        {autoscalingManaged ? (
          <p className="mt-2 text-xs text-secondary">Set by auto-scaling</p>
        ) : (
          <form
            className="mt-2 flex min-w-0 max-w-full flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              const value = Number(new FormData(event.currentTarget).get('slots'));
              if (!Number.isInteger(value) || value < MIN_HOST_SLOTS || value > MAX_HOST_SLOTS) {
                return;
              }
              onSlots(host.host, value);
            }}
          >
            <input
              key={`${host.host}:${concurrency.requested ?? 'default'}`}
              name="slots"
              type="number"
              min={MIN_HOST_SLOTS}
              max={MAX_HOST_SLOTS}
              step={1}
              defaultValue={concurrency.requested ?? host.slots_total ?? MIN_HOST_SLOTS}
              aria-label={`Turns at once for ${name}`}
              disabled={busy}
              className="ui-input w-20 min-w-0 max-w-full tabular-nums"
            />
            <button
              type="submit"
              aria-disabled={busy}
              className="ui-button ui-button-secondary px-3 py-1.5 text-xs ui-button-held"
            >
              Apply
            </button>
          </form>
        )}
        {concurrency.launchError !== null && (
          <ErrorText as="span" role="alert" className="mt-1 block text-xs">
            {concurrency.launchError}
          </ErrorText>
        )}
        {concurrency.newSandboxError !== null && (
          <span role="alert" className="mt-1 block text-xs text-status-warning">
            {concurrency.newSandboxError}
          </span>
        )}
      </div>
    </td>
  );
}

function SandboxesCell({ facts }: { facts: HostGroupCapacity }) {
  const sandboxTitle = [facts.sandboxes.explanation, ...facts.sandboxes.reasons.map(reasonLabel)]
    .filter((part): part is string => Boolean(part))
    .join(' ');
  return (
    <td data-label="Sandboxes" title={sandboxTitle || undefined}>
      <div className={hostStyles.value}>
        <span
          className={`block ${facts.sandboxes.staleOnly ? 'text-status-warning' : 'text-foreground'}`}
        >
          {facts.sandboxes.text}
        </span>
        {facts.sandboxes.partial && (
          <span className="mt-0.5 block text-xs text-status-warning">
            {facts.sandboxes.reasons.length > 0
              ? facts.sandboxes.reasons.map(reasonLabel).join(' · ')
              : 'Partial coverage'}
          </span>
        )}
      </div>
    </td>
  );
}

function ActionsCell({
  host,
  busy,
  onUndrain,
  onRemove,
}: {
  host: AgentRunnerHost;
  busy: boolean;
  onUndrain: () => void;
  onRemove: () => void;
}) {
  return (
    <td className={hostStyles.actions}>
      <div className="flex flex-wrap items-center gap-2">
        {/* Draining is not offered as an action of its
              own: Remove drains a busy host by itself. Only
              a host already held back without a deployment
              owning it — a pending removal, or a drain made
              through the API — gets the way back. */}
        {host.status === 'draining' && !host.drain_fence_active && (
          <button
            type="button"
            aria-disabled={busy}
            onClick={onUndrain}
            className="ui-button ui-button-secondary px-3 py-1.5 text-xs ui-button-held"
          >
            {host.removal_pending ? 'Cancel removal' : 'Resume new work'}
          </button>
        )}
        <button
          type="button"
          aria-disabled={busy}
          onClick={() => {
            if (!busy) onRemove();
          }}
          className="ui-button ui-button-secondary text-xs text-status-error ui-button-held"
        >
          {host.removal_pending ? 'Remove now' : 'Remove from pool'}
        </button>
      </div>
    </td>
  );
}
