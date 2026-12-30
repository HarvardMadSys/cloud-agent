import Link from 'next/link';

import { idOf, valueInWords } from '@/components/features/admin/values/words';
import { Bone } from '@/components/ui/Bone';

import { SECTION_LINK } from '../../console';
import type { PoolRead } from '../../hosts/AutoscalingDrawer';
import { AUTO_SCALING_HREF } from '../../serverName';
import type { ServerChoices } from '../choices';
import type { GroupParts } from '../SubjectGroups';
import { subjectHref } from '../subjects';
import type { ConfigurationState } from '../useConfiguration';
import { unreadInWords, type Unread } from '../useServerChoices';
import { FreeNodesButton, type OnlyType } from './FreeNodesButton';
import { KeyNames } from './KeyNames';
import { NewServersRows, type SetupRead } from './NewServersRows';
import { NodeTypeNamed } from './NodeTypeNamed';
import { isObject, namedNodeType, withNodeType, withoutNodeType } from './nodeTypes';
import { PageRow } from './PageRow';
import { PoolStopped } from './PoolStopped';

export interface ComputeParts {
  /** The auto-scaling pool as it is now. */
  pool: PoolRead;
  unread: Unread;
  /** The accounts, the keys, the setups or the settings are others now. */
  onChanged: () => void;
  onDenied: (cause: unknown) => void;
}

const HOST_KEYS =
  'Each new server registers its SSH host key when it first starts. Connections to it are checked ' +
  'against that key.';
const NEW_SERVERS =
  'New servers start from these. Servers already added keep theirs, and so does auto-scaling ' +
  'while it is on. Only the lease length can be changed as a server is added.';

const text = (value: unknown) => (typeof value === 'string' ? value : '');

/** A setting as it is on screen, and what puts another value into it. */
function settingOf({ catalogue, editor }: ConfigurationState, document: string, key: string) {
  const field = catalogue.fields.find((one) => idOf(one) === idOf({ document, key }));
  return field && { field, value: editor.valueOf(field), onChange: editor.edit };
}

const freeNodes = (settings: ConfigurationState, document: string, only?: OnlyType) => {
  const list = settingOf(settings, document, 'cloudlab.node_types');
  return list && <FreeNodesButton {...list} only={only} />;
};

/** What stands beside the settings of new servers. */
export function serversParts(
  settings: ConfigurationState,
  { unread, onChanged, onDenied }: ComputeParts,
  setup: SetupRead,
): GroupParts {
  const saved = settings.configuration?.documents.compute?.settings;
  return {
    'New servers': {
      before: (
        <NewServersRows
          read={setup}
          hasKey={Boolean(saved?.ssh_connection_id?.value)}
          unread={unreadInWords(unread, new Set(['ssh-key']))}
          onChanged={onChanged}
          onDenied={onDenied}
        />
      ),
    },
    CloudLab: { about: NEW_SERVERS, actions: freeNodes(settings, 'compute') },
    Chameleon: { about: NEW_SERVERS },
  };
}

/** The one node type that the template's parameters ask for, and what changes it. */
function onlyType(settings: ConfigurationState): OnlyType | undefined {
  const parameters = settingOf(settings, 'autoscaling', 'cloudlab.bindings');
  const parameter = text(settingOf(settings, 'autoscaling', 'cloudlab.node_type_binding')?.value);
  if (!parameters || !parameter) return undefined;
  const now = text(parameters.value);
  const put = (to: string) => parameters.onChange(parameters.field, to);
  return {
    type: namedNodeType(now, parameter),
    broken: !isObject(now),
    onOnly: (type) =>
      put(type ? withNodeType(now, parameter, type) : withoutNodeType(now, parameter)),
  };
}

/** The SSH key of new servers, which auto-scaling signs in with too. It is chosen on Servers. */
function sshKeyRow(
  settings: ConfigurationState,
  { connections }: ServerChoices,
  { unread, onDenied }: ComputeParts,
) {
  const key = settingOf(settings, 'compute', 'ssh_connection_id');
  if (!key) return null;
  const { label, description, choices = [] } = key.field;
  const value = text(key.value);
  const now = valueInWords(key.field, value);
  const saved = connections?.find(({ id }) => id === value);
  // Until the keys are read only its ID is known.
  const waits = value && !unread.what['ssh-key'] && !choices.some((one) => one.value !== value);
  return (
    <PageRow
      label={label}
      about={description}
      href={subjectHref('servers', key.field.key)}
      verb="Change"
    >
      {waits ? <Bone className="h-2.5 w-24" /> : null}
      {saved ? <KeyNames keys={[saved]} nameOf={() => now} onDenied={onDenied} /> : null}
      {waits || saved ? null : now}
    </PageRow>
  );
}

/** What stands beside the settings of auto-scaling. */
export function autoScalingParts(
  settings: ConfigurationState,
  servers: ServerChoices,
  compute: ComputeParts,
): GroupParts {
  const revision = settings.configuration?.documents.autoscaling?.revision ?? 0;
  const provider = settingOf(settings, 'autoscaling', 'provider_id');
  const only = provider?.value === 'cloudlab' ? onlyType(settings) : undefined;
  return {
    Pool: {
      actions: (
        <Link href={AUTO_SCALING_HREF} className={SECTION_LINK}>
          What it does now
        </Link>
      ),
      before: <PoolStopped read={compute.pool} revision={revision} />,
      under: { connection_id: sshKeyRow(settings, servers, compute) },
    },
    Hardware: {
      about: HOST_KEYS,
      actions: only ? freeNodes(settings, 'autoscaling', only) : null,
      before: only?.type ? (
        <NodeTypeNamed type={only.type} onList={() => only.onOnly(null)} />
      ) : null,
    },
  };
}
