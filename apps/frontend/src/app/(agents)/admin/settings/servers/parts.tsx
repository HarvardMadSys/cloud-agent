import { idOf } from '@/components/features/admin/values/words';

import type { GroupParts } from '../SubjectGroups';
import type { ConfigurationState } from '../useConfiguration';
import { FreeNodesButton } from './FreeNodesButton';
import { NewServersRows } from './NewServersRows';
import { NodeTypeNamed } from './NodeTypeNamed';
import { PoolStopped } from './PoolStopped';

export interface ComputeParts {
  /** The accounts, the keys, the setups or the settings are others now. */
  onChanged: () => void;
  onDenied: () => void;
}

const HOST_KEYS =
  'Each new server registers its SSH host key when it first starts. Connections to it are checked ' +
  'against that key.';

const text = (value: unknown) => (typeof value === 'string' ? value : '');

/** A setting as it is on screen, and what puts another value into it. */
function settingOf({ catalogue, editor }: ConfigurationState, document: string, key: string) {
  const field = catalogue.fields.find((one) => idOf(one) === idOf({ document, key }));
  return field && { field, value: editor.valueOf(field), onChange: editor.edit };
}

const freeNodes = (settings: ConfigurationState, document: string) => {
  const list = settingOf(settings, document, 'cloudlab.node_types');
  return list && <FreeNodesButton {...list} />;
};

/** What stands beside the settings of new servers. */
export function serversParts(
  settings: ConfigurationState,
  { onChanged, onDenied }: ComputeParts,
): GroupParts {
  const { revision = 0, settings: saved } = settings.configuration?.documents.compute ?? {};
  return {
    'New servers': {
      before: (
        <NewServersRows
          revision={revision}
          hasKey={Boolean(saved?.ssh_connection_id?.value)}
          onChanged={onChanged}
          onDenied={onDenied}
        />
      ),
    },
    CloudLab: { actions: freeNodes(settings, 'compute') },
  };
}

/** The line that says that the parameters name a node type, under which the list is not used. */
function namedNodeType(settings: ConfigurationState) {
  const parameters = settingOf(settings, 'autoscaling', 'cloudlab.bindings');
  const parameter = settingOf(settings, 'autoscaling', 'cloudlab.node_type_binding');
  if (!parameters) return null;
  return (
    <NodeTypeNamed
      parameters={text(parameters.value)}
      parameter={text(parameter?.value)}
      onChange={(to) => parameters.onChange(parameters.field, to)}
    />
  );
}

/** What stands beside the settings of auto-scaling. */
export function autoScalingParts(
  settings: ConfigurationState,
  { onDenied }: ComputeParts,
): GroupParts {
  const revision = settings.configuration?.documents.autoscaling?.revision ?? 0;
  const provider = settingOf(settings, 'autoscaling', 'provider_id');
  const isCloudLab = provider?.value === 'cloudlab';
  return {
    Pool: { before: <PoolStopped revision={revision} onDenied={onDenied} /> },
    Hardware: {
      about: HOST_KEYS,
      actions: isCloudLab ? freeNodes(settings, 'autoscaling') : null,
      before: isCloudLab ? namedNodeType(settings) : null,
    },
  };
}
