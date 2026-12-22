import type { ReactNode } from 'react';

import type { ComputeCatalog, ComputeConnection } from '@/lib/api/compute';

import { Field, inputClass } from './compute-ui';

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
    ...connections.map((connection) => ({
      value: connection.id,
      label: `${connection.name}${connection.status === 'verified' ? '' : ' (not verified)'}`,
      disabled: connection.status !== 'verified',
    })),
  ];
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-4 border-t border-border pt-5" aria-label={title}>
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  );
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
  return (
    <Field label={label}>
      <input
        className={inputClass}
        type="number"
        required
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(event) => onChange(Number(event.target.value))}
      />
    </Field>
  );
}

export function NodeTypesField({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Field label="Preferred node types (top to bottom)">
      <textarea
        className={`${inputClass} font-mono`}
        rows={6}
        spellCheck={false}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </Field>
  );
}

export function RegisteredHostKeys() {
  return (
    <div className="rounded-xl border border-border bg-surface p-3 text-sm">
      <span className="font-medium">SSH host-key checking</span>
      <span className="mt-1 block text-secondary">
        Registered by each node at first boot (required)
      </span>
    </div>
  );
}
