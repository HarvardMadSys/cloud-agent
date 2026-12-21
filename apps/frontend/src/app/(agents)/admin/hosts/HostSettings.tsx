'use client';

// Sandbox settings — container resources, turn and repository limits,
// sessions per sandbox, idle timeouts and terminal limits — set from the admin
// pages instead of in each server's `.env`.
//
// Two places, one precedence: the Settings page sets a value for every server,
// and a server's own panel on the Servers page can set one that wins over it.
// Clearing a value falls back a level, ending at the deployment's built-in
// default. Nothing here claims a value is in force until the server
// reports applying it.

import Link from 'next/link';
import { useState } from 'react';
import { Select } from '@/components/ui/Select';

import type { AgentRunnerHost, HostSettingDefinition, HostSettingValues } from '@/lib/api/admin';

import {
  AdvancedSettings,
  SettingsSection,
  usePendingEditors,
  useReportPending,
  type ReportPending,
} from '../SettingsSection';
import { SettingHelp } from '../settings/SettingHelp';

import {
  amountIn,
  factNote,
  formatSettingValue,
  type InputUnit,
  inputUnits,
  parseSettingInput,
  rolloutText,
  settingFact,
  shorteningEffect,
  unitFor,
} from './settings';

type OnChange = (key: string, value: number | null) => void;

/** A server as the admin pages name it, with the host that speaks for it. */
export interface NamedHost {
  name: string;
  host: AgentRunnerHost;
}

const INPUT_CLASS =
  'ui-input min-h-11 w-24 shrink-0 px-2 tabular-nums disabled:cursor-not-allowed disabled:opacity-50 aria-[invalid=true]:border-status-error';
const UNIT_CLASS =
  'ui-input min-h-11 w-20 shrink-0 px-2 disabled:cursor-not-allowed disabled:opacity-50';
const BUTTON_CLASS = 'ui-button ui-button-primary min-h-11 min-w-16';
const CLEAR_CLASS = 'ui-button ui-button-ghost min-h-11 text-xs';

/** The group a sandbox setting is listed in. */
function settingGroup(key: string): string {
  if (['sandbox_cpu_millicores', 'sandbox_memory_mib', 'sandbox_disk_mib'].includes(key)) {
    return 'Container resources';
  }
  if (
    [
      'agent_timeout_s',
      'source_import_max_mib',
      'chat_idle_timeout_s',
      'shared_resident_capacity',
    ].includes(key)
  ) {
    return 'Session limits';
  }
  if (key.startsWith('terminal_')) return 'Terminal limits';
  if (key.startsWith('workspace_')) return 'Workspace limits';
  if (key === 'storage_min_available_mib') return 'Storage admission';
  if (key === 'lease_ttl_s') return 'Leases';
  // New definitions stay visible until their group has been decided.
  return 'Other settings';
}

/**
 * The sections both pages list, in order. The Settings page collapses the
 * advanced ones, which most deployments keep at their defaults, under one
 * Advanced section; a server's own panel shows them all.
 */
const SECTIONS = [
  {
    title: 'Session resources',
    description: 'Container resources and limits for running sessions.',
    groups: ['Container resources', 'Session limits', 'Other settings'],
    advanced: false,
  },
  {
    title: 'Terminal and storage limits',
    description: 'Terminal, workspace and storage admission limits.',
    groups: ['Terminal limits', 'Workspace limits', 'Storage admission'],
    advanced: true,
  },
  {
    title: 'Turn handoff',
    description:
      "How long a claimed turn waits for its server's renewal before another server may take it.",
    groups: ['Leases'],
    advanced: true,
  },
];

/** Whether the Settings page lists a sandbox setting under its collapsed Advanced section. */
export function isAdvancedHostSetting(key: string): boolean {
  const group = settingGroup(key);
  return SECTIONS.some((section) => section.advanced && section.groups.includes(group));
}

/** Keep the same organization for defaults and individual server overrides. */
function organizeSettings(definitions: HostSettingDefinition[]) {
  return SECTIONS.map(({ groups, ...section }) => ({
    ...section,
    groups: groups
      .map((title) => ({
        title,
        definitions: definitions.filter((definition) => settingGroup(definition.key) === title),
      }))
      .filter((group) => group.definitions.length > 0),
  })).filter((section) => section.groups.length > 0);
}

type SettingsSectionOf = ReturnType<typeof organizeSettings>[number];

/** What saving a lower value than the one in use would cut short, if anything. */
function shorteningNote(
  definition: HostSettingDefinition,
  typed: ReturnType<typeof parseSettingInput> | null,
  current: number | null,
): string | null {
  return typed !== null && 'value' in typed && current !== null && typed.value < current
    ? shorteningEffect(definition, typed.value)
    : null;
}

/**
 * One value's amount, unit, Save and clear.
 *
 * Re-keyed on the saved value by its parent, like the execution-slots field:
 * a poll landing mid-edit does not reset what the admin is typing, and a saved
 * change does replace it. The amount is typed in a unit — 8 h, not 28800 —
 * and sent in the setting's own seconds, MiB or millicores.
 */
function SettingForm({
  definition,
  saved,
  placeholder,
  label,
  clearLabel,
  busy,
  targetId,
  onChange,
  onPendingChange,
}: {
  definition: HostSettingDefinition;
  saved: number | null;
  placeholder: number | null;
  label: string;
  clearLabel: string;
  busy: boolean;
  targetId?: string;
  onChange: OnChange;
  /** Told while the field holds an unsaved amount or an error, which must stay in view. */
  onPendingChange?: ReportPending;
}) {
  // What this level uses now: its own value, else the one it inherits.
  const current = saved ?? placeholder;
  const units = inputUnits(definition);
  const startUnit = unitFor(definition, current ?? definition.default);
  const startAmount = saved === null ? '' : amountIn(saved, startUnit);
  const [unit, setUnit] = useState<InputUnit | null>(startUnit);
  const [amount, setAmount] = useState(startAmount);
  const [error, setError] = useState<string | null>(null);
  const dirty = amount !== startAmount || (amount !== '' && unit !== startUnit);
  const typed = amount.trim() === '' ? null : parseSettingInput(definition, amount, unit);
  const effect = shorteningNote(definition, typed, current);
  useReportPending(definition.key, dirty || error !== null, onPendingChange);
  const errorId = `setting-error-${label.replace(/[^a-zA-Z0-9_-]/g, '-')}`;
  return (
    <div>
      <form
        noValidate
        className="flex flex-wrap items-center gap-2 sm:justify-end"
        onSubmit={(event) => {
          event.preventDefault();
          const parsed = parseSettingInput(definition, amount, unit);
          if ('error' in parsed) {
            setError(parsed.error);
            return;
          }
          setError(null);
          if (parsed.value !== saved) onChange(definition.key, parsed.value);
        }}
      >
        <input
          id={targetId}
          name="value"
          type="number"
          inputMode={units.length > 0 ? 'decimal' : 'numeric'}
          step="any"
          value={amount}
          onChange={(event) => {
            setAmount(event.target.value);
            setError(null);
          }}
          placeholder={current === null ? undefined : amountIn(current, unit)}
          aria-label={label}
          aria-invalid={error !== null}
          aria-describedby={error !== null ? errorId : undefined}
          disabled={busy}
          className={INPUT_CLASS}
        />
        {/* The unit and the clear button keep their space on every row, so the
            inputs line up down the column whether or not a row has a unit or
            a value to clear. A row with nothing to clear holds an inert,
            hidden button rather than none. */}
        {units.length > 0 ? (
          <Select
            aria-label={`${label} unit`}
            // With no unit chosen yet, the field shows the first, as a native select did.
            value={unit ?? units[0]}
            onValueChange={(next) => {
              setUnit(next);
              setError(null);
            }}
            disabled={busy}
            className={UNIT_CLASS}
            options={units.map((option) => ({ value: option, label: option }))}
          />
        ) : (
          <span aria-hidden className="hidden w-20 shrink-0 sm:block" />
        )}
        <button type="submit" disabled={busy || !dirty} className={BUTTON_CLASS}>
          Save
        </button>
        <button
          type="button"
          disabled={busy || saved === null}
          aria-hidden={saved === null ? true : undefined}
          tabIndex={saved === null ? -1 : undefined}
          onClick={() => {
            setError(null);
            onChange(definition.key, null);
          }}
          className={`${CLEAR_CLASS} ${saved === null ? 'hidden sm:inline-flex sm:invisible' : ''}`}
        >
          {clearLabel}
        </button>
      </form>
      {error !== null ? (
        <p
          id={errorId}
          role="alert"
          className="mt-2 text-xs leading-5 text-status-error sm:text-right"
        >
          {error}
        </p>
      ) : (
        effect !== null && (
          <p className="mt-2 text-xs leading-5 text-status-warning sm:text-right">{effect}</p>
        )
      )}
    </div>
  );
}

/** The values set for every server, each with how far it has reached. */
export function GlobalSettingsCard({
  title,
  definitions,
  values,
  servers,
  busy,
  onChange,
}: {
  title: string;
  definitions: HostSettingDefinition[];
  values: HostSettingValues;
  servers: NamedHost[];
  busy: boolean;
  onChange: OnChange;
}) {
  const [advancedPending, reportPending] = usePendingEditors();
  const sections = organizeSettings(definitions);
  const advanced = sections.filter((section) => section.advanced);
  const shared = { values, servers, busy, onChange };
  return (
    <div className="ui-card mt-6 p-4 sm:p-6">
      <h2 className="text-lg font-semibold tracking-tight text-foreground">{title}</h2>
      <p className="mt-2 text-sm leading-6 text-muted">
        Defaults for every server. Individual servers can override these values.
      </p>
      {sections
        .filter((section) => !section.advanced)
        .map((section) => (
          <GlobalSettingsSection key={section.title} section={section} {...shared} />
        ))}
      {advanced.length > 0 && (
        <AdvancedSettings
          count={
            advanced.flatMap(({ groups }) => groups.flatMap((group) => group.definitions)).length
          }
          description="Terminal, workspace and storage limits and the turn lease, which most deployments keep at their defaults."
          pending={advancedPending}
          className="mt-6"
        >
          {advanced.map((section) => (
            <GlobalSettingsSection
              key={section.title}
              section={section}
              {...shared}
              onPendingChange={reportPending}
              className="mt-6 first:mt-0"
            />
          ))}
        </AdvancedSettings>
      )}
    </div>
  );
}

/** One titled section of the values set for every server. */
function GlobalSettingsSection({
  section,
  values,
  servers,
  busy,
  onChange,
  onPendingChange,
  className,
}: {
  section: SettingsSectionOf;
  values: HostSettingValues;
  servers: NamedHost[];
  busy: boolean;
  onChange: OnChange;
  onPendingChange?: ReportPending;
  className?: string;
}) {
  const hosts = servers.map(({ host }) => host);
  const names = new Map(servers.map(({ name, host }) => [host.host, name] as const));
  const nameOf = (host: AgentRunnerHost) => names.get(host.host) ?? host.host;
  return (
    <SettingsSection title={section.title} description={section.description} className={className}>
      {section.groups.map((group) => (
        <div key={group.title} className="mt-5 first:mt-0">
          <h4 className="text-sm font-semibold text-foreground">{group.title}</h4>
          {group.definitions.map((definition, index) => {
            const saved = values[definition.key] ?? null;
            return (
              <div
                key={definition.key}
                className={`grid gap-4 py-5 xl:grid-cols-[minmax(0,1fr)_auto] xl:items-start xl:gap-8 ${
                  index > 0 ? 'border-t border-border' : ''
                }`}
              >
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium text-foreground">
                    {definition.label}
                    {saved !== null && (
                      <span className="ml-2 inline-flex rounded-md bg-surface-muted px-2 py-0.5 text-xs font-normal tabular-nums text-muted">
                        {formatSettingValue(definition, saved)}
                      </span>
                    )}
                  </p>
                  <SettingHelp
                    id={`host-setting-${definition.key}-help`}
                    text={definition.description}
                    guide={definition.guide}
                    about={definition.label}
                    className="mt-1.5 text-sm leading-6 text-muted"
                  />
                  <p className="mt-2 text-xs leading-5 text-muted">
                    {rolloutText(definition, values, hosts, nameOf)}
                  </p>
                </div>
                <div className="min-w-0">
                  <SettingForm
                    key={`${definition.key}:${saved ?? 'unset'}`}
                    targetId={`host-setting-${definition.key}`}
                    definition={definition}
                    saved={saved}
                    placeholder={definition.default}
                    label={`${definition.label} for all servers`}
                    clearLabel="Use deployment default"
                    busy={busy}
                    onChange={onChange}
                    onPendingChange={onPendingChange}
                  />
                </div>
              </div>
            );
          })}
        </div>
      ))}
    </SettingsSection>
  );
}

/** One server's values: what it uses, where from, and its own overrides. */
const SETTINGS_LINK_CLASS =
  'ui-focus-ring rounded font-medium text-accent underline underline-offset-2 hover:text-accent-hover';

/** Points from the Servers page to the settings every server shares. */
export function ServerDefaultsNote() {
  return (
    <p className="mt-6 max-w-3xl text-sm leading-6 text-muted">
      Settings for every server are in Settings:{' '}
      <Link href="/admin/settings?tab=sandbox" className={SETTINGS_LINK_CLASS}>
        sandbox defaults
      </Link>
      ,{' '}
      <Link href="/admin/settings?tab=versions" className={SETTINGS_LINK_CLASS}>
        agent versions
      </Link>{' '}
      and{' '}
      <Link href="/admin/settings?tab=compute" className={SETTINGS_LINK_CLASS}>
        compute setup
      </Link>
      . To override a sandbox setting on one server, open its Details below.
    </p>
  );
}

export function ServerSettingsPanel({
  name,
  host,
  definitions,
  globalValues,
  busy,
  onChange,
}: {
  name: string;
  host: AgentRunnerHost;
  definitions: HostSettingDefinition[];
  globalValues: HostSettingValues;
  busy: boolean;
  onChange: OnChange;
}) {
  return (
    <section aria-label={`Sandbox settings for ${name}`} className="mt-6 min-w-0">
      <h3 className="text-base font-semibold text-foreground">Sandbox</h3>
      <p className="mt-2 text-sm leading-6 text-muted">
        Values set here override the defaults for every server in{' '}
        <Link
          href="/admin/settings?tab=sandbox"
          className="ui-focus-ring rounded text-accent underline underline-offset-4 hover:text-accent-hover"
        >
          Settings › Sandbox
        </Link>
        .
      </p>
      <div className="mt-4 min-w-0" role="region" aria-label={`Sandbox settings table for ${name}`}>
        {organizeSettings(definitions).map((section) => (
          <SettingsSection
            key={section.title}
            title={section.title}
            description={section.description}
          >
            {section.groups.map((group) => (
              <div key={group.title} className="mt-5 first:mt-0">
                <h4 className="text-sm font-semibold text-foreground">{group.title}</h4>
                <div
                  className="ui-focus-ring mt-3 overflow-x-auto rounded-xl border border-border"
                  tabIndex={0}
                  role="region"
                  aria-label={`${group.title} table for ${name}`}
                >
                  <table className="w-full min-w-[36rem] text-left text-sm">
                    <caption className="sr-only">
                      {group.title} for {name}
                    </caption>
                    <thead className="border-b border-border bg-surface-muted text-xs text-muted">
                      <tr>
                        <th scope="col" className="px-4 py-3 font-medium">
                          Setting
                        </th>
                        <th scope="col" className="px-4 py-3 font-medium">
                          In use
                        </th>
                        <th scope="col" className="px-4 py-3 text-right font-medium">
                          This server only
                        </th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-border">
                      {group.definitions.map((definition) => {
                        const fact = settingFact(definition, globalValues, host);
                        const override = host.settings_desired[definition.key] ?? null;
                        return (
                          <tr key={definition.key}>
                            <th
                              scope="row"
                              className="px-4 py-4 align-top font-medium text-foreground"
                            >
                              {definition.label}
                            </th>
                            <td className="px-4 py-4 align-top">
                              <span className="block whitespace-nowrap tabular-nums text-foreground">
                                {fact.inUse === null
                                  ? '—'
                                  : formatSettingValue(definition, fact.inUse)}
                              </span>
                              <span
                                className={`mt-1 block text-xs leading-5 ${
                                  fact.state === 'applied' ? 'text-muted' : 'text-status-warning'
                                }`}
                              >
                                {factNote(fact)}
                              </span>
                            </td>
                            <td className="px-4 py-4 align-top">
                              <SettingForm
                                key={`${definition.key}:${override ?? 'unset'}`}
                                definition={definition}
                                saved={override}
                                placeholder={fact.admin ?? definition.default}
                                label={`${definition.label} for ${name}`}
                                clearLabel="Use default"
                                busy={busy}
                                onChange={onChange}
                              />
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            ))}
          </SettingsSection>
        ))}
      </div>
    </section>
  );
}
