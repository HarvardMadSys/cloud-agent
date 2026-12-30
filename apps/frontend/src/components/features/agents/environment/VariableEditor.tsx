'use client';

import { Disclosure } from '@/components/ui/Disclosure';
import { useState } from 'react';
import { FormField } from '@/components/ui/FormField';
import { useT } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import { Disclosing } from '@/components/ui/Disclosing';
import { EmptyState } from '@/components/ui/EmptyState';
import { Select } from '@/components/ui/Select';
import { CloseIcon, MoreIcon } from '@/components/ui/icons';
import type { EnvironmentPhase, EnvironmentVariable, VariableEdit } from '@/lib/api/environments';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { IconButton } from '@/components/ui/IconButton';
import { PlainValue, SecretValue } from './VariableValue';

export function variableEdits(values: EnvironmentVariable[]): VariableEdit[] {
  return values.map(({ name, secret, phase, value, is_set }) => ({
    name,
    secret,
    phase,
    original_name: name,
    original_secret: secret,
    operation: 'keep',
    ...(!secret ? { value: value ?? '', original_value: value ?? '' } : {}),
    ...(secret && is_set === false ? { original_empty: true } : {}),
  }));
}

/** A saved row back at its saved type and value: keep it, rather than replace it. */
function asSaved(value: VariableEdit): Partial<VariableEdit> | null {
  if (!value.original_name || value.secret !== value.original_secret) return null;
  if (value.original_secret) {
    // A Secret's value is never shown: an empty field means "leave it as it is".
    return value.value ? null : { operation: 'keep', value: undefined };
  }
  return value.value === value.original_value ? { operation: 'keep' } : null;
}

export function kindOptions(t: Translator) {
  return [
    { value: 'secret', label: t('environment.secret') },
    { value: 'ordinary', label: t('environment.ordinary') },
  ];
}

const PHASE_LABELS = {
  both: 'environment.both',
  setup: 'environment.setupOnly',
  runtime: 'environment.runtimeOnly',
} as const;

function secretPlaceholder(value: VariableEdit): TranslationKey {
  if (value.operation !== 'keep') return 'environment.value';
  return value.original_empty ? 'environment.secretEmpty' : 'environment.secretSet';
}

function ValueField({
  value,
  onChange,
}: {
  value: VariableEdit;
  onChange: (value: string) => void;
}) {
  const t = useT();
  const shared = {
    label: `${t('environment.value')} ${value.name}`,
    value: value.value ?? '',
    onChange,
  };
  if (!value.secret) return <PlainValue {...shared} placeholder={t('environment.value')} />;
  return (
    <SecretValue
      {...shared}
      placeholder={t(secretPlaceholder(value))}
      clearLabel={t('environment.clearValueOf', {
        name: value.name || t('environment.variableName'),
      })}
    />
  );
}

/**
 * A variable's phase is a rarer choice, so it sits behind each row's options button and shows as a
 * tag only when it is not both. `inherited` are the owner's globals: each one not redefined here
 * is listed read-only, with a way to redefine it for this environment.
 */
export function VariableEditor({
  values,
  onChange,
  inherited = [],
  team = false,
}: {
  values: VariableEdit[];
  onChange: (values: VariableEdit[]) => void;
  inherited?: EnvironmentVariable[];
  /** The environment is a team's: the rules say when each member's own globals apply. */
  team?: boolean;
}) {
  const t = useT();
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  function update(index: number, patch: Partial<VariableEdit>) {
    onChange(
      values.map((value, i) => {
        if (i !== index) return value;
        const next = { ...value, ...patch };
        return next.operation === 'remove' ? next : { ...next, ...asSaved(next) };
      }),
    );
  }
  function remove(index: number) {
    // A saved variable is removed by the save; one added since is just dropped.
    if (values[index].original_name) update(index, { operation: 'remove', value: undefined });
    else onChange(values.filter((_, i) => i !== index));
    setExpanded(new Set());
  }
  function toggle(index: number) {
    const next = new Set(expanded);
    if (next.has(index)) next.delete(index);
    else next.add(index);
    setExpanded(next);
  }
  const defined = new Set(values.filter((v) => v.operation !== 'remove').map((v) => v.name));
  const fromGlobal = inherited.filter((v) => !defined.has(v.name));
  const rows = values.filter((v) => v.operation !== 'remove');
  return (
    <div className="space-y-3">
      {rows.length === 0 && fromGlobal.length === 0 ? (
        <EmptyState boxed>{t('environment.noVariablesYet')}</EmptyState>
      ) : (
        <div className="divide-y divide-border rounded-lg border border-border">
          {values.map((value, index) => {
            if (value.operation === 'remove') return null;
            const open = expanded.has(index);
            const label = value.name || t('environment.variableName');
            return (
              <Disclosing key={index} open={open} className="space-y-2 p-2">
                <div className="grid grid-cols-[minmax(0,1fr)_auto] items-start gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_7rem_auto]">
                  {/* A saved variable keeps its name: renaming is removing and adding. */}
                  {value.original_name ? (
                    <code className="flex min-h-8 min-w-0 items-center truncate px-1 text-sm text-foreground">
                      {value.name}
                    </code>
                  ) : (
                    <input
                      aria-label={t('environment.variableName')}
                      className="ui-input min-w-0 font-mono"
                      placeholder="VARIABLE_NAME"
                      value={value.name}
                      autoComplete="off"
                      spellCheck={false}
                      onChange={(e) => update(index, { name: e.target.value })}
                    />
                  )}
                  <div className="flex items-center gap-1 sm:order-last">
                    <IconButton
                      label={t('environment.moreOptions', { name: label })}
                      aria-expanded={open}
                      onClick={() => toggle(index)}
                    >
                      <MoreIcon />
                    </IconButton>
                    <IconButton
                      label={t('environment.removeVariable', { name: label })}
                      onClick={() => remove(index)}
                      danger
                    >
                      <CloseIcon />
                    </IconButton>
                  </div>
                  <ValueField
                    value={value}
                    onChange={(typed) => update(index, { value: typed, operation: 'replace' })}
                  />
                  <Select
                    aria-label={`${t('environment.type')} ${value.name}`}
                    className="ui-input col-span-2 sm:col-span-1"
                    value={value.secret ? 'secret' : 'ordinary'}
                    options={kindOptions(t)}
                    onValueChange={(next) => {
                      const secret = next === 'secret';
                      // A typed or saved Secret is never shown in a plain field. A saved ordinary
                      // value that was only marked Secret is kept.
                      const hidden =
                        value.operation === 'replace' || value.original_secret !== false;
                      update(index, {
                        secret,
                        ...(value.secret && !secret && hidden
                          ? { operation: 'replace', value: '' }
                          : {}),
                      });
                    }}
                  />
                </div>
                {value.phase !== 'both' && !open ? (
                  <p className="px-1 text-xs text-secondary">{t(PHASE_LABELS[value.phase])}</p>
                ) : null}
                {open ? (
                  <div data-disclosure-body="" className="rounded-md bg-surface-muted p-2">
                    <FormField
                      layout="inline"
                      label={t('environment.phase')}
                      about={t('environment.phaseHelp')}
                    >
                      <Select<EnvironmentPhase>
                        aria-label={`${t('environment.phase')} ${value.name}`}
                        className="ui-input"
                        value={value.phase}
                        onValueChange={(phase) => update(index, { phase })}
                        options={[
                          { value: 'both', label: t('environment.both') },
                          { value: 'setup', label: t('environment.setupOnly') },
                          { value: 'runtime', label: t('environment.runtimeOnly') },
                        ]}
                      />
                    </FormField>
                  </div>
                ) : null}
              </Disclosing>
            );
          })}
          {fromGlobal.map((v) => (
            <div
              key={`global-${v.name}`}
              className="flex flex-wrap items-center gap-x-3 gap-y-1 bg-surface-muted/50 px-3 py-2"
            >
              <code className="min-w-0 truncate text-sm text-foreground">{v.name}</code>
              <span className="min-w-0 flex-1 truncate font-mono text-xs text-secondary">
                {!v.secret ? v.value : v.is_set === false ? t('environment.emptyValue') : '••••••'}
              </span>
              <span className="text-xs text-secondary">{t('environment.fromGlobal')}</span>
              <Button
                look="ghost"
                className="text-xs"
                onClick={() =>
                  onChange([
                    ...values,
                    {
                      name: v.name,
                      secret: v.secret,
                      phase: v.phase,
                      value: '',
                      operation: 'replace',
                    },
                  ])
                }
              >
                {t('environment.overrideHere')}
              </Button>
            </div>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <Button
          onClick={() =>
            onChange([
              ...values,
              { name: '', secret: true, phase: 'both', value: '', operation: 'replace' },
            ])
          }
        >
          <span aria-hidden="true">+</span>
          {t('environment.addVariable')}
        </Button>
        <Disclosure className="text-xs text-secondary" summary={t('environment.rules')}>
          <ul className="mt-2 max-w-md list-disc space-y-1 pl-4">
            <li>{t('environment.variablesHint')}</li>
            <li>{t('environment.inferenceKeys')}</li>
            <li>{t('environment.reservedKeys')}</li>
            <li>{t('environment.shortSecret')}</li>
            {team ? <li>{t('environment.teamGlobals')}</li> : null}
          </ul>
        </Disclosure>
      </div>
    </div>
  );
}
