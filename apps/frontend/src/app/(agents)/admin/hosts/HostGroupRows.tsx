'use client';

// The rows of one group of servers on the Servers page: each server's row,
// and under the open one its details band with the capacity panel and the
// sandbox settings. The page owns the state; the open panel's history and the
// source it reads come in as `panel`, since only one row is ever open.

import { type ComponentProps, Fragment } from 'react';

import type { AgentRunnerHost, HostSettingDefinition, HostSettingValues } from '@/lib/api/admin';
import type { ComputeServerSnapshot } from '@/lib/api/compute';
import { TableDetailRow } from '@/components/ui/TableDetailRow';

import CapacityPanel from './CapacityPanel';
import HostRow from './HostRow';
import { ServerSettingsPanel } from './HostSettings';
import { type HostGroupCapacity, groupCapacityFacts } from './capacity';
import type { serverInventory } from './format';

type ServerGroup = ReturnType<typeof serverInventory>[number];

/** What the open row's capacity panel shows, apart from the row's own facts. */
export type OpenPanel = Omit<
  ComponentProps<typeof CapacityPanel>,
  'id' | 'name' | 'sandboxes' | 'stale'
>;

function panelIdFor(name: string): string {
  return `capacity-panel-${name.replace(/[^a-zA-Z0-9_-]/g, '-')}`;
}

interface HostGroupRowsProps {
  servers: ServerGroup[];
  elapsedMs: number;
  /** The open server's name, if any. */
  expanded: string | null;
  /** The open server's capacity, read for its panel. */
  openFacts: HostGroupCapacity | null;
  panel: OpenPanel;
  computeInventory: ComputeServerSnapshot | null;
  busy: boolean;
  settingDefinitions: HostSettingDefinition[];
  hostSettings: HostSettingValues;
  onToggle: (name: string, facts: HostGroupCapacity) => void;
  onSlots: (host: string, slots: number) => Promise<void>;
  onUndrain: (name: string, host: string) => void;
  onRemove: (host: AgentRunnerHost) => void;
  onServerSetting: (host: string, key: string, value: number | null) => void;
}

export default function HostGroupRows({
  servers,
  elapsedMs,
  expanded,
  openFacts,
  panel,
  computeInventory,
  busy,
  settingDefinitions,
  hostSettings,
  onToggle,
  onSlots,
  onUndrain,
  onRemove,
  onServerSetting,
}: HostGroupRowsProps) {
  return servers.map(({ name, host, members }) => {
    if (!host) return null;
    const facts = groupCapacityFacts(members, elapsedMs);
    const open = expanded === name;
    const panelId = panelIdFor(name);
    return (
      <Fragment key={name}>
        <HostRow
          name={name}
          host={host}
          facts={facts}
          open={open}
          panelId={panelId}
          computeInventory={computeInventory}
          busy={busy}
          onToggle={() => onToggle(name, facts)}
          onSlots={onSlots}
          onUndrain={() => onUndrain(name, host.host)}
          onRemove={() => onRemove(host)}
        />
        {/* The band is the detail surface, and the panel draws on it directly. */}
        <TableDetailRow open={open} columns={8} className="pb-6 pt-4">
          {() =>
            openFacts && (
              <>
                <CapacityPanel
                  id={panelId}
                  name={name}
                  sandboxes={openFacts.sandboxes}
                  stale={openFacts.stale}
                  {...panel}
                />
                {settingDefinitions.length > 0 && (
                  <ServerSettingsPanel
                    name={name}
                    host={host}
                    definitions={settingDefinitions}
                    globalValues={hostSettings}
                    busy={busy}
                    onChange={(key, value) => onServerSetting(host.host, key, value)}
                  />
                )}
              </>
            )
          }
        </TableDetailRow>
      </Fragment>
    );
  });
}
