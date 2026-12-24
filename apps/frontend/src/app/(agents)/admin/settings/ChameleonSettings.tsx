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
  { key: 'image', label: 'Image' },
  { key: 'flavor', label: 'Flavor' },
  { key: 'network', label: 'Network' },
  { key: 'public_network', label: 'Floating IP network' },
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
      about="New Chameleon servers start from these. Only the initial duration can be changed as a server is added. An auto-scaling policy copies them for the fields it leaves blank when it is saved, then keeps its own values."
      reviewDescription="Servers already added and saved auto-scaling policies keep theirs."
      savedNotice="Chameleon defaults saved."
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
          <Section level={3} ruled={false} title="Lease">
            <DefaultField
              label="Initial duration (hours)"
              about={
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
              about="A lease takes the first type with a node free for its whole length. One type per line. Leave blank to take any bare-metal node."
            />
          </Section>

          <Section level={3} ruled={false} title="Image and network">
            {RESOURCES.map(({ key, label }) => (
              <DefaultField
                key={key}
                label={label}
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

          <Section level={3} ruled={false} title="Access">
            <DefaultField
              label="Chameleon SSH user"
              about="cc on Chameleon’s own images."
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
