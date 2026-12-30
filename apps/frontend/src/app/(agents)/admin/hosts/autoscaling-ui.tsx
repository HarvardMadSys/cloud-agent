import { FormField } from '@/components/ui/FormField';
import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';

import { useFieldsLocked } from '../settings/fieldsLocked';
import { FORM_ROW, inputClass } from './compute-ui';
import { UNUSABLE } from './ComputeCredentials';

/** Providers that can grow the auto-scaling pool, in the order offered. */
export const AUTOSCALING_PROVIDERS = ['cloudlab', 'chameleon'] as const;
export type AutoscalingProviderId = (typeof AUTOSCALING_PROVIDERS)[number];

/** A provider field's default from the catalog, when it has one. */
export function fieldDefault(
  catalog: ComputeCatalog,
  provider: AutoscalingProviderId,
  key: string,
): unknown {
  return catalog.providers
    .find((entry) => entry.id === provider)
    ?.fields.find((field) => field.key === key)?.default;
}

/** A provider's default node-type preference list. */
export function defaultNodeTypes(
  catalog: ComputeCatalog,
  provider: AutoscalingProviderId,
): string[] {
  const value = fieldDefault(catalog, provider, 'node_types');
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === 'string')
    : [];
}

/** Saved connections to choose from; one not yet verified is listed but cannot be chosen. */
export function connectionOptions(connections: ComputeConnection[]) {
  return [
    { value: '', label: 'Select…' },
    ...connections.map(({ id, name, status }) => ({
      value: id,
      label: status === 'verified' ? name : name + (UNUSABLE[status] ?? ' (not verified)'),
      disabled: status !== 'verified',
    })),
  ];
}

export function NumericField({
  label,
  value,
  min,
  max,
  step,
  onChange,
}: {
  label: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  onChange: (value: number) => void;
}) {
  const locked = useFieldsLocked();
  return (
    <FormField layout="setting" label={label}>
      <input
        className={inputClass}
        type="number"
        required
        disabled={locked}
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
      />
    </FormField>
  );
}

export function NodeTypesField({
  value,
  hint = '',
  onChange,
}: {
  value: string;
  /** What more to know while typing, after how to separate them. */
  hint?: string;
  onChange: (value: string) => void;
}) {
  const locked = useFieldsLocked();
  return (
    <FormField
      layout="setting"
      label="Preferred node types (top to bottom)"
      hint={`One per line, or separated by commas.${hint}`}
    >
      <textarea
        className={`${inputClass} font-mono`}
        rows={6}
        disabled={locked}
        spellCheck={false}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </FormField>
  );
}

export function RegisteredHostKeys() {
  return (
    <div className={`${FORM_ROW} text-sm`}>
      <span className="font-medium text-foreground">SSH host-key checking</span>
      <span className="block text-xs leading-5 text-secondary">
        Registered by each node at first boot (required)
      </span>
    </div>
  );
}
