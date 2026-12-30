import type { ReactNode } from 'react';

import { EmptyState } from '@/components/ui/EmptyState';
import type { ComputeOperation } from '@/lib/api/compute';

import { serverHref, type ServerTab } from '../../serverName';
import { LeaseTab } from './LeaseTab';
import { hasLease } from './oneServer';
import { ServerValues, type ServerValuesProps } from './ServerValues';
import { SettingsTab } from './SettingsTab';
import { TabPanel } from './TabPanel';

export interface ValueTabsProps extends ServerValuesProps {
  /** Chooses the machine, where a server has several. */
  nodeBar: ReactNode;
  onOperation: (operation: ComputeOperation) => void;
  onShowOperation: (id: string) => void;
}

/** The Settings and Lease tabs of a server, whose values are saved together. */
export function ValueTabs({ nodeBar, onOperation, onShowOperation, ...props }: ValueTabsProps) {
  const { tab, server, nodes, node, address, pool, inventory } = props;
  const { allocation } = server;
  const linkTo = (place: string, item: ServerTab) =>
    `${window.location.origin}${serverHref(place, item)}`;
  return (
    <ServerValues {...props}>
      <TabPanel shown={tab === 'settings'}>
        {nodeBar}
        <SettingsTab
          shown={tab === 'settings'}
          server={server}
          node={node}
          // Of several machines, the address by its host leads to this one.
          address={linkTo(nodes.length > 1 && node ? node.host.host : address, 'settings')}
          pool={pool}
          inventory={inventory}
        />
      </TabPanel>
      <TabPanel shown={tab === 'lease'}>
        {allocation && hasLease(allocation) ? (
          <LeaseTab
            shown={tab === 'lease'}
            allocation={allocation}
            address={linkTo(address, 'lease')}
            inventory={inventory}
            onOperation={onOperation}
            onShowOperation={onShowOperation}
          />
        ) : (
          <EmptyState>This server has no lease.</EmptyState>
        )}
      </TabPanel>
    </ServerValues>
  );
}
