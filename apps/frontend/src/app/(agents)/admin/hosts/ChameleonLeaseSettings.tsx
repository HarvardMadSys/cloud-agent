import { FormField } from '@/components/ui/FormField';
import type { CloudLabAutoscalingConfiguration, ComputeCatalog } from '@/lib/api/compute';
import { Section } from '@/components/ui/Section';

import { fieldDefault, NodeTypesField, NumericField, RegisteredHostKeys } from './autoscaling-ui';
import { FORM_ROW, inputClass } from './compute-ui';

type TextKey = 'image' | 'flavor' | 'network' | 'public_network' | 'ssh_username';

const RESOURCE_NAME = '[A-Za-z0-9][A-Za-z0-9_.:\\-]{0,127}';

const TEXT_FIELDS: { key: TextKey; label: string; pattern: string; maxLength: number }[] = [
  { key: 'image', label: 'Image', pattern: RESOURCE_NAME, maxLength: 128 },
  { key: 'flavor', label: 'Flavor', pattern: RESOURCE_NAME, maxLength: 128 },
  { key: 'network', label: 'Network', pattern: RESOURCE_NAME, maxLength: 128 },
  { key: 'public_network', label: 'Floating IP network', pattern: RESOURCE_NAME, maxLength: 128 },
  {
    key: 'ssh_username',
    label: 'Chameleon SSH user',
    pattern: '[a-zA-Z_][a-zA-Z0-9_.\\-]*',
    maxLength: 64,
  },
];

/** Settings blank keys out of the saved policy, so the provider's defaults apply. */
export const CHAMELEON_OPTIONAL_KEYS: readonly TextKey[] = TEXT_FIELDS.map((field) => field.key);

/** The Chameleon bare-metal lease each auto-scaled Host is created from. */
export default function ChameleonLeaseSettings({
  catalog,
  configuration,
  nodeTypes,
  onConfiguration,
  onNodeTypes,
}: {
  catalog: ComputeCatalog;
  configuration: CloudLabAutoscalingConfiguration;
  nodeTypes: string;
  onConfiguration: (
    change: (configuration: CloudLabAutoscalingConfiguration) => CloudLabAutoscalingConfiguration,
  ) => void;
  onNodeTypes: (value: string) => void;
}) {
  const durationDefault = fieldDefault(catalog, 'chameleon', 'duration');
  return (
    <Section level={3} title="Chameleon lease">
      <p className={`${FORM_ROW} text-xs leading-5 text-secondary`}>
        Each Host is a one-node bare-metal lease with a reserved floating IP. Leave a field blank to
        use the default shown.
      </p>
      <>
        <NumericField
          label="Initial duration (hours)"
          value={
            configuration.duration ?? (typeof durationDefault === 'number' ? durationDefault : 24)
          }
          min={1}
          max={168}
          onChange={(value) => onConfiguration((current) => ({ ...current, duration: value }))}
        />
        {TEXT_FIELDS.map(({ key, label, pattern, maxLength }) => {
          const placeholder = fieldDefault(catalog, 'chameleon', key);
          return (
            <FormField layout="setting" key={key} label={label}>
              <input
                className={inputClass}
                maxLength={maxLength}
                pattern={pattern}
                autoComplete="off"
                placeholder={typeof placeholder === 'string' ? placeholder : undefined}
                value={configuration[key] ?? ''}
                onChange={(event) =>
                  onConfiguration((current) => ({ ...current, [key]: event.target.value }))
                }
              />
            </FormField>
          );
        })}
      </>
      <NodeTypesField value={nodeTypes} onChange={onNodeTypes} />
      <p className={`${FORM_ROW} text-xs leading-5 text-secondary`}>
        Leases try each node type from top to bottom until one has a free node. Enter one type per
        line, or separate with commas.
      </p>
      <RegisteredHostKeys />
    </Section>
  );
}
