import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';

import type { ReviewRow } from '../settings/ReviewChangesDialog';
import { valueInWords } from '../settings/reviewRows';
import type { AutoscalingProviderId } from './autoscaling-ui';
import { defaultNodeTypeBinding, type Draft } from './autoscalingPolicy';
import { parseStringList } from './compute-ui';

/** What the review needs to name the IDs a policy holds. */
export interface AutoscalingNames {
  catalog: ComputeCatalog;
  connections: ComputeConnection[];
}

/** A setting of the auto-scaling form, as its review names and shows it. */
interface Field {
  key: string;
  label: string;
  value: (draft: Draft, names: AutoscalingNames) => unknown;
  /** Only a pool of this provider has the setting. */
  provider?: AutoscalingProviderId;
}

const minutes = (seconds: number) => seconds / 60;

/** A provider's initial duration, or "Default" when the policy names none. */
const duration = (draft: Draft) => draft.policy.configuration.duration ?? 'Default';

/** The profile parameters on one line, or the text as typed when it is not JSON. */
function bindingsInWords(text: string): string {
  try {
    return JSON.stringify(JSON.parse(text));
  } catch {
    return text;
  }
}

const PROVIDER_FIELDS: Field[] = [
  {
    key: 'provider_id',
    label: 'Provider',
    value: ({ policy }, { catalog }) =>
      catalog.providers.find((entry) => entry.id === policy.provider_id)?.label ??
      policy.provider_id,
  },
  {
    key: 'connection_id',
    label: 'Verified account',
    value: ({ policy }, { connections }) =>
      connections.find((connection) => connection.id === policy.connection_id)?.name ??
      policy.connection_id,
  },
  {
    key: 'sandbox_storage_path',
    label: 'Sandbox storage path',
    value: ({ policy }) => policy.sandbox_storage_path,
  },
  {
    key: 'deployment_profiles',
    label: 'Deployment profiles',
    value: ({ policy }, { catalog }) =>
      policy.deployment_profiles.map(
        (id) => catalog.deployment_profiles.find((profile) => profile.id === id)?.label ?? id,
      ),
  },
];

const CLOUDLAB_FIELDS: Field[] = [
  ['project', 'CloudLab project'],
  ['group', 'Project group'],
  ['profile_project', 'Template project'],
  ['profile_name', 'Template name'],
  ['ssh_username', 'CloudLab SSH user'],
].map(([key, label]) => ({
  key,
  label,
  provider: 'cloudlab',
  value: ({ policy }: Draft) => policy.configuration[key as keyof Draft['policy']['configuration']],
}));

const CHAMELEON_FIELDS: Field[] = [
  ['image', 'Image'],
  ['flavor', 'Flavor'],
  ['network', 'Network'],
  ['public_network', 'Floating IP network'],
  ['ssh_username', 'Chameleon SSH user'],
].map(([key, label]) => ({
  key: `chameleon_${key}`,
  label,
  provider: 'chameleon',
  value: ({ policy }: Draft) => policy.configuration[key as keyof Draft['policy']['configuration']],
}));

const RENEWAL_FIELDS: Field[] = [
  {
    key: 'renewal_enabled',
    label: 'Request renewal automatically',
    value: ({ policy }) => policy.renewal_policy.enabled,
  },
  {
    key: 'renewal_reason',
    label: 'Renewal reason',
    value: ({ policy }) => policy.renewal_policy.reason,
  },
  ...(
    [
      ['renew_before_seconds', 'Request before expiry (minutes)'],
      ['extend_to_horizon_seconds', 'Extend ahead of now (minutes)'],
      ['stop_new_groups_before_seconds', 'Stop new sandboxes before expiry (minutes)'],
      ['stop_claims_before_seconds', 'Stop all new turns before expiry (minutes)'],
      [
        'move_out_before_seconds',
        'Move sandboxes to other servers before expiry (minutes, 0 = never)',
      ],
    ] as const
  ).map(([key, label]) => ({
    key,
    label,
    value: ({ policy }: Draft) => minutes(policy.renewal_policy[key]),
  })),
];

/** Every setting of the form, in the order the form shows them. */
const FIELDS: Field[] = [
  { key: 'enabled', label: 'Auto-scaling', value: ({ policy }) => policy.enabled },
  { key: 'min_hosts', label: 'Minimum hosts', value: ({ policy }) => policy.min_hosts },
  { key: 'max_hosts', label: 'Maximum hosts', value: ({ policy }) => policy.max_hosts },
  ...PROVIDER_FIELDS,
  ...CLOUDLAB_FIELDS.slice(0, 4),
  { key: 'duration', label: 'Initial duration (hours)', value: duration },
  ...CLOUDLAB_FIELDS.slice(4),
  ...CHAMELEON_FIELDS,
  {
    key: 'node_types',
    label: 'Preferred node types (top to bottom)',
    value: (draft) => parseStringList(draft.nodeTypes),
  },
  {
    key: 'node_type_binding',
    label: 'Node type profile parameter',
    provider: 'cloudlab',
    value: ({ policy }, { catalog }) =>
      policy.configuration.node_type_binding ?? defaultNodeTypeBinding(catalog),
  },
  {
    key: 'bindings',
    label: 'Profile parameters (JSON object)',
    provider: 'cloudlab',
    value: (draft) => bindingsInWords(draft.bindings),
  },
  ...RENEWAL_FIELDS,
  {
    key: 'scale_up_sustain_seconds',
    label: 'Scale-up sustain (seconds)',
    value: ({ policy }) => policy.scale_up_sustain_seconds,
  },
  {
    key: 'cooldown_seconds',
    label: 'Decision cooldown (seconds)',
    value: ({ policy }) => policy.cooldown_seconds,
  },
  {
    key: 'scale_down_idle_seconds',
    label: 'Scale-down idle (seconds)',
    value: ({ policy }) => policy.scale_down_idle_seconds,
  },
  {
    key: 'scale_down_enabled',
    label: 'Allow guarded scale-down',
    value: ({ policy }) => policy.scale_down_enabled,
  },
];

const NOTES: Record<string, string> = {
  provider_id:
    "The pool grows with the new provider. The old provider's settings do not carry over.",
};

/**
 * The settings `draft` changes from `saved`, as the review shows them. A
 * provider's own settings are compared only for the provider the draft uses.
 */
export function autoscalingReviewRows(
  saved: Draft | null,
  draft: Draft,
  names: AutoscalingNames,
): ReviewRow[] {
  if (saved === null) return [];
  return FIELDS.flatMap(({ key, label, value, provider }) => {
    if (provider && provider !== draft.policy.provider_id) return [];
    const current = valueInWords(value(saved, names));
    const next = valueInWords(value(draft, names));
    if (current === next) return [];
    return [{ key, label, current, next, ...(NOTES[key] ? { note: NOTES[key] } : {}) }];
  });
}
