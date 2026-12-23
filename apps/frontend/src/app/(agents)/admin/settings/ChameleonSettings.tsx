'use client';

import {
  getChameleonDefaults,
  saveChameleonDefaults,
  type ChameleonDefaults,
} from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import {
  DefaultField,
  NODE_TYPES_LABEL,
  NodeTypesField,
  ProviderDefaults,
  type ProviderDefaultsProps,
} from './ProviderDefaults';
import type { ReviewField } from './reviewRows';

const RESOURCE_NAME = '[A-Za-z0-9][A-Za-z0-9_.:\\-]{0,127}';

const RESOURCES = [
  { key: 'image', label: 'Image', hint: 'The image each node boots.' },
  { key: 'flavor', label: 'Flavor', hint: 'The bare-metal flavor; baremetal at both sites.' },
  { key: 'network', label: 'Network', hint: 'The network each node joins.' },
  {
    key: 'public_network',
    label: 'Floating IP network',
    hint: 'Where each lease reserves its public address.',
  },
] as const;

const FIELDS: ReviewField<ChameleonDefaults>[] = [
  { key: 'duration', label: 'Initial duration (hours)' },
  { key: 'node_types', label: NODE_TYPES_LABEL },
  ...RESOURCES.map(({ key, label }) => ({ key, label })),
  { key: 'ssh_username', label: 'Chameleon SSH user' },
];

/** `maxDuration` is the catalog's bound for a lease, once the catalog has loaded. */
export default function ChameleonSettings({
  maxDuration,
  ...page
}: ProviderDefaultsProps & { maxDuration?: number }) {
  return (
    <ProviderDefaults
      {...page}
      provider="chameleon"
      name="Chameleon"
      description="Set up Chameleon once for every new Chameleon server: its node types, image, networks and SSH access. Add server uses these and does not ask for them again; only the initial duration can change per server. An auto-scaling policy takes these for the fields it leaves blank when it is saved, then keeps its own values: change them in the policy."
      reviewDescription="New Chameleon servers, and auto-scaling policies saved from now on, start from these defaults. Check the values before applying."
      savedNotice="Chameleon defaults saved. New servers and new auto-scaling policies start from them; a saved policy keeps its own values."
      fields={FIELDS}
      read={getChameleonDefaults}
      write={saveChameleonDefaults}
      durationProblem={(hours) => {
        if (Number.isInteger(hours) && hours >= 1 && hours <= (maxDuration ?? hours)) return null;
        return maxDuration === undefined
          ? 'Initial duration must be a whole number of hours, at least 1.'
          : `Initial duration must be a whole number from 1 to ${maxDuration} hours.`;
      }}
    >
      {(editor) => (
        <>
          <Section
            level={3}
            ruled={false}
            title="Lease"
            description="How long a new lease lasts, and the bare-metal hardware it reserves."
          >
            <DefaultField
              label="Initial duration (hours)"
              hint={
                <>
                  {maxDuration === undefined ? '' : `A lease lasts at most ${maxDuration} hours. `}
                  Chameleon extends a lease only within 48 hours of its end.
                </>
              }
              was={editor.was}
              aria-label="Chameleon initial duration (hours)"
              type="number"
              min={1}
              max={maxDuration}
              step={1}
              required
              value={editor.draft.duration}
              onValue={(value) => editor.edit({ duration: Number(value) })}
            />
            <NodeTypesField
              editor={editor}
              name="Chameleon preferred node types (top to bottom)"
              rows={7}
              hint="A lease reserves the first type with a node free for its whole length. Put one type per line, or separate with commas. Leave blank to take any bare-metal node."
            />
          </Section>

          <Section
            level={3}
            ruled={false}
            title="Image and network"
            description="What each node boots and how it is reached. The defaults suit both bare-metal sites."
          >
            {RESOURCES.map(({ key, label, hint }) => (
              <DefaultField
                key={key}
                label={label}
                hint={hint}
                was={editor.was}
                aria-label={`Chameleon ${label.toLowerCase()}`}
                maxLength={128}
                pattern={RESOURCE_NAME}
                required
                autoComplete="off"
                value={editor.draft[key]}
                onValue={(value) => editor.edit({ [key]: value })}
              />
            ))}
          </Section>

          <Section
            level={3}
            ruled={false}
            title="Access"
            description="The user the control plane signs in as, with the SSH key in Settings → Compute."
          >
            <DefaultField
              label="Chameleon SSH user"
              hint="cc on Chameleon’s own images."
              was={editor.was}
              maxLength={64}
              pattern="[a-zA-Z_][a-zA-Z0-9_.\-]*"
              required
              autoComplete="off"
              value={editor.draft.ssh_username}
              onValue={(value) => editor.edit({ ssh_username: value })}
            />
          </Section>
        </>
      )}
    </ProviderDefaults>
  );
}
