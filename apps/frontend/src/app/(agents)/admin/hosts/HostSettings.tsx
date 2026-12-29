'use client';

// Sandbox settings — container resources, turn and repository limits,
// sessions per sandbox, idle timeouts and terminal limits — set from the admin
// pages instead of in each server's `.env`.
//
// Two places, one precedence: the Settings page sets a value for every server
// (`settings/SandboxDefaults.tsx`), and a server's own page, here, can set one that wins over it.
// Clearing a value falls back a level, ending at the deployment's built-in
// default. Nothing here claims a value is in force until the server
// reports applying it.

import Link from 'next/link';
import { useState } from 'react';
import { Select } from '@/components/ui/Select';

import type { AgentRunnerHost, HostSettingDefinition, HostSettingValues } from '@/lib/api/admin';
import { ErrorText } from '@/components/ui/ErrorText';
import { SECTION_HEADING, Section } from '@/components/ui/Section';
import { DATA_ROW, DATA_TABLE, DATA_TD, DATA_TH } from '@/components/ui/dataTable';
import { TableScroll } from '@/components/ui/TableScroll';

import { HeadingAbout } from '../console';
import { SUBGROUP_HEADING } from '../settings/settingRows';

import {
  amountIn,
  factNote,
  formatSettingValue,
  type InputUnit,
  inputUnits,
  parseSettingInput,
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
  'ui-input w-24 shrink-0 px-2 tabular-nums disabled:cursor-not-allowed disabled:opacity-50';
const UNIT_CLASS = 'ui-input w-20 shrink-0 px-2 disabled:cursor-not-allowed disabled:opacity-50';
const BUTTON_CLASS = 'ui-button ui-button-primary min-w-16';
const CLEAR_CLASS = 'ui-button ui-button-ghost text-xs';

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
      'restore_points_per_sandbox',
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
 * Advanced section; a server's own page shows them all.
 */
const SECTIONS = [
  {
    title: 'Session resources',
    groups: ['Container resources', 'Session limits', 'Other settings'],
    advanced: false,
  },
  {
    title: 'Terminal and storage limits',
    groups: ['Terminal limits', 'Workspace limits', 'Storage admission'],
    advanced: true,
  },
  {
    title: 'Turn handoff',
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
export function organizeSettings(definitions: HostSettingDefinition[]) {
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

export type SettingsSectionOf = ReturnType<typeof organizeSettings>[number];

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
  onChange,
}: {
  definition: HostSettingDefinition;
  saved: number | null;
  placeholder: number | null;
  label: string;
  clearLabel: string;
  busy: boolean;
  onChange: OnChange;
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
  const errorId = `setting-error-${label.replace(/[^a-zA-Z0-9_-]/g, '-')}`;
  return (
    <div>
      <form
        noValidate
        className="flex flex-wrap items-center gap-2 sm:justify-end"
        onSubmit={(event) => {
          event.preventDefault();
          if (busy) return;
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
        <button
          type="submit"
          disabled={!dirty}
          aria-disabled={busy}
          className={`${BUTTON_CLASS} ui-button-held`}
        >
          Save
        </button>
        <button
          type="button"
          disabled={saved === null}
          aria-disabled={busy}
          aria-hidden={saved === null ? true : undefined}
          tabIndex={saved === null ? -1 : undefined}
          onClick={() => {
            if (busy) return;
            setError(null);
            onChange(definition.key, null);
          }}
          className={`${CLEAR_CLASS} ${saved === null ? 'hidden sm:inline-flex sm:invisible' : ''} ui-button-held`}
        >
          {clearLabel}
        </button>
      </form>
      {error !== null ? (
        <ErrorText id={errorId} role="alert" className="mt-2 text-xs leading-5 sm:text-right">
          {error}
        </ErrorText>
      ) : (
        effect !== null && (
          <p className="mt-2 text-xs leading-5 text-status-warning sm:text-right">{effect}</p>
        )
      )}
    </div>
  );
}

/** One server's values: what it uses, where from, and its own overrides. */
const SETTINGS_LINK_CLASS =
  'ui-focus-ring rounded font-medium text-accent underline underline-offset-2 hover:text-accent-hover';

/** The same in the note below, 44px high under a finger: its lines are that far apart there. */
const NOTE_LINK_CLASS = `${SETTINGS_LINK_CLASS} [@media(pointer:coarse)]:inline-block`;

/** Points from the Servers page to the settings every server shares. */
export function ServerDefaultsNote() {
  return (
    <p className="mt-1 max-w-3xl text-[13px] leading-5 text-secondary max-sm:mt-3 [@media(pointer:coarse)]:-mb-2 [@media(pointer:coarse)]:mt-0 [@media(pointer:coarse)]:leading-[44px]">
      Settings for every server:{' '}
      <Link href="/admin/settings?tab=sandbox" className={NOTE_LINK_CLASS}>
        sandbox defaults
      </Link>
      ,{' '}
      <Link href="/admin/settings?tab=versions" className={NOTE_LINK_CLASS}>
        agent versions
      </Link>{' '}
      and{' '}
      <Link href="/admin/settings?tab=compute" className={NOTE_LINK_CLASS}>
        compute setup
      </Link>
      .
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
    <section aria-label={`Sandbox settings for ${name}`} className="min-w-0">
      <div className="border-b border-border pb-2">
        <HeadingAbout
          name="Sandbox"
          about={
            <>
              Values set here override the defaults for every server in{' '}
              <Link href="/admin/settings?tab=sandbox" className={SETTINGS_LINK_CLASS}>
                Settings › Sandbox
              </Link>
              .
            </>
          }
        >
          <h2 className={SECTION_HEADING}>Sandbox</h2>
        </HeadingAbout>
      </div>
      <div className="mt-4 min-w-0" role="region" aria-label={`Sandbox settings table for ${name}`}>
        {organizeSettings(definitions).map((section) => (
          <Section
            level={3}
            ruled={false}
            className="mt-4"
            key={section.title}
            title={section.title}
          >
            {section.groups.map((group) => (
              <div key={group.title} className="mt-5 first:mt-0">
                <h4 className={SUBGROUP_HEADING}>{group.title}</h4>
                <TableScroll label={`${group.title} table for ${name}`} className="mt-1">
                  {/* Fixed, so that the tables' columns are one under another. */}
                  <table className={`min-w-[44rem] table-fixed ${DATA_TABLE}`}>
                    <caption className="sr-only">
                      {group.title} for {name}
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col" className={`${DATA_TH} w-[21%] pl-0`}>
                          Setting
                        </th>
                        <th scope="col" className={DATA_TH}>
                          In use
                        </th>
                        <th scope="col" className={`${DATA_TH} w-[23.5rem] pr-0`}>
                          This server only
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {group.definitions.map((definition) => {
                        const fact = settingFact(definition, globalValues, host);
                        const override = host.settings_desired[definition.key] ?? null;
                        return (
                          <tr key={definition.key} className={DATA_ROW}>
                            <th
                              scope="row"
                              className={`${DATA_TD} pl-0 align-top font-medium text-foreground`}
                            >
                              {definition.label}
                            </th>
                            <td className={`${DATA_TD} align-top`}>
                              <span className="block whitespace-nowrap tabular-nums text-foreground">
                                {fact.inUse === null
                                  ? '—'
                                  : formatSettingValue(definition, fact.inUse)}
                              </span>
                              <span
                                className={`mt-1 block text-xs leading-5 ${
                                  fact.state === 'applied'
                                    ? 'text-secondary'
                                    : 'text-status-warning'
                                }`}
                              >
                                {factNote(fact)}
                              </span>
                            </td>
                            <td className={`${DATA_TD} pr-0 align-top`}>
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
                </TableScroll>
              </div>
            ))}
          </Section>
        ))}
      </div>
    </section>
  );
}
