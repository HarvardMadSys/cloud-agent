import { EmptyState } from '@/components/ui/EmptyState';
import { FormField } from '@/components/ui/FormField';
import { Section } from '@/components/ui/Section';
import { MAX_HOST_SLOTS, MIN_HOST_SLOTS, type AgentRunnerHost } from '@/lib/api/admin';

import { DETAIL_COLUMN } from '../../console';
import { concurrencyFacts, executionSlotsCell } from '../../hosts/capacity';
import { ServerSettingsPanel } from '../../hosts/HostSettings';
import ServerAccess from '../../hosts/ServerAccess';
import type { HostActions } from '../../hosts/useHostActions';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import type { ServerInventory } from '../../hosts/useServerInventory';
import type { OneServer, ServerNode } from './oneServer';

export function SettingsTab({
  server: { allocation },
  node,
  pool: { pool, busy },
  inventory,
  actions,
}: {
  server: OneServer;
  node: ServerNode | undefined;
  pool: RunnerPool;
  inventory: ServerInventory;
  actions: HostActions;
}) {
  const definitions = pool?.hostSettingDefinitions ?? [];
  const access = allocation && inventory.catalog;
  if (!node && !access) return <EmptyState>No agent reports from this server.</EmptyState>;
  return (
    <div className={`${DETAIL_COLUMN} max-w-[46rem]`}>
      {node && (
        <Section title="Capacity">
          {allocation?.blocked_reasons.some(({ code }) => code === 'autoscaling_managed') ? (
            <FixedTurns host={node.host} />
          ) : (
            <TurnsAtOnce
              name={node.name}
              host={node.host}
              busy={busy !== false}
              actions={actions}
            />
          )}
        </Section>
      )}
      {node && definitions.length > 0 && (
        <ServerSettingsPanel
          key={node.host.host}
          name={node.name}
          host={node.host}
          definitions={definitions}
          globalValues={pool?.hostSettings ?? {}}
          busy={busy !== false}
          onChange={(key, value) => actions.setSetting(node.host.host, key, value)}
        />
      )}
      {access && (
        <ServerAccess
          allocation={allocation}
          allocations={inventory.allocations}
          catalog={access}
          connections={inventory.connections}
          onSaved={inventory.keepConnection}
        />
      )}
    </div>
  );
}

const TURNS = 'Turns at once';

/** How many turns the host runs, and how far a saved number has reached it. */
function turnsNote(host: AgentRunnerHost): string {
  const { text, note } = executionSlotsCell(host);
  return note === null ? text : `${text} · ${note}`;
}

function FixedTurns({ host }: { host: AgentRunnerHost }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-x-8 gap-y-1 py-2 text-sm">
      <span>
        <span className="font-medium text-foreground">{TURNS}</span>
        <span className="block text-xs leading-5 text-secondary">{turnsNote(host)}</span>
      </span>
      <span className="text-secondary">Set by auto-scaling</span>
    </div>
  );
}

/**
 * A limit, not a fleet size: the host starts a process per turn as it claims one, so the number is
 * bounded only by the protocol's floor and a guard against a typing error.
 *
 * The field is re-keyed on the saved value, so that a poll landing in the middle of an edit keeps
 * what is typed, and a saved change replaces it. Saving is not applying: the note under the name
 * says which happened.
 */
function TurnsAtOnce({
  name,
  host,
  busy,
  actions,
}: {
  name: string;
  host: AgentRunnerHost;
  busy: boolean;
  actions: HostActions;
}) {
  const { requested } = concurrencyFacts(host);
  return (
    <form
      onSubmit={(event) => {
        event.preventDefault();
        const value = Number(new FormData(event.currentTarget).get('slots'));
        if (!Number.isInteger(value) || value < MIN_HOST_SLOTS || value > MAX_HOST_SLOTS) return;
        actions.setSlots(host.host, value);
      }}
    >
      <FormField layout="setting" label={TURNS} hint={turnsNote(host)}>
        {(field) => (
          <div className="flex items-center gap-2 sm:justify-end">
            <input
              {...field}
              key={`${host.host}:${requested ?? 'default'}`}
              name="slots"
              type="number"
              min={MIN_HOST_SLOTS}
              max={MAX_HOST_SLOTS}
              step={1}
              defaultValue={requested ?? host.slots_total ?? MIN_HOST_SLOTS}
              aria-label={`${TURNS} for ${name}`}
              disabled={busy}
              className="ui-input w-24 tabular-nums"
            />
            <button
              type="submit"
              aria-disabled={busy}
              className="ui-button ui-button-secondary ui-button-held"
            >
              Apply
            </button>
          </div>
        )}
      </FormField>
    </form>
  );
}
