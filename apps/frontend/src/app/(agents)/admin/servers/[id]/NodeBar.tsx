import { FormField } from '@/components/ui/FormField';
import { Select } from '@/components/ui/Select';

import { LiveState } from '../../hosts/ComputeServerList';
import { hostStatusLabel } from '../../hosts/format';
import { removalWaits, type HostActions } from '../../hosts/useHostActions';
import type { RunnerPool } from '../../hosts/useRunnerPool';
import { NodeReason, PauseButton } from './nodeState';
import type { ServerNode } from './oneServer';

/** For a server of several machines: which one the tab shows, its state and its actions. */
export function NodeBar({
  nodes,
  node,
  onPick,
  pool: { busy, readAtMs },
  actions,
}: {
  nodes: ServerNode[];
  node: ServerNode;
  onPick: (name: string) => void;
  pool: RunnerPool;
  actions: HostActions;
}) {
  const { name, host } = node;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
      <FormField layout="inline" label="Node">
        <Select
          className="ui-input px-3"
          value={name}
          onValueChange={onPick}
          options={nodes.map((item) => ({ value: item.name, label: item.name }))}
        />
      </FormField>
      <LiveState read={() => hostStatusLabel(host)} />
      <NodeReason host={host} readAtMs={readAtMs} />
      <div className="ml-auto flex flex-wrap gap-2">
        <PauseButton node={node} busy={busy !== false} actions={actions} />
        <button
          type="button"
          className="ui-button ui-button-secondary ui-button-held text-status-error"
          aria-disabled={busy !== false}
          onClick={() => {
            if (busy === false) actions.remove(host);
          }}
        >
          {removalWaits(host) ? 'Remove now' : 'Remove node'}
        </button>
      </div>
    </div>
  );
}
