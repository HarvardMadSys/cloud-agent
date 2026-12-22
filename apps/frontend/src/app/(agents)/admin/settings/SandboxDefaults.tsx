'use client';

// The sandbox settings set for every server, edited like every other settings
// card: Edit a section, change its values, review them, then Apply changes. A
// server's own value, set on the Servers page, still wins over these.

import { useRef, useState } from 'react';

import { Select } from '@/components/ui/Select';
import type { HostSettingDefinition, HostSettingValues } from '@/lib/api/admin';

import {
  AdvancedSettings,
  usePendingEditors,
  useReportPending,
  type ReportPending,
} from '../SettingsSection';
import { organizeSettings, type NamedHost, type SettingsSectionOf } from '../hosts/HostSettings';
import {
  amountIn,
  formatSettingValue,
  inputUnits,
  parseSettingInput,
  rolloutText,
  shorteningEffect,
  unitFor,
  type InputUnit,
} from '../hosts/settings';
import { CHANGED_SINCE_REVIEW, type ReviewOutcome, type ReviewRow } from './ReviewChangesDialog';
import { EditButton, EditingBadge, OpenReview, ReviewFooter, useReview } from './ReviewedEditing';
import { SettingHelp } from './SettingHelp';
import { SettingsIcon } from './SettingsIcon';

/** What a save sends: a value per setting, or null for the deployment default. */
export type SandboxDefaultChanges = Record<string, number | null>;

/** Saves the reviewed changes of the section titled `section`. */
type OnSave = (changes: SandboxDefaultChanges, section: string) => Promise<ReviewOutcome>;

/** What a review saves, and the saved values it shows as current. */
interface ReviewedChanges {
  changes: SandboxDefaultChanges;
  current: SandboxDefaultChanges;
}

/** A field being edited: the amount as typed, in its unit. An empty amount is the default. */
interface Draft {
  amount: string;
  unit: InputUnit | null;
}

const INPUT_CLASS =
  'ui-input min-h-11 w-24 shrink-0 px-2 tabular-nums aria-[invalid=true]:border-status-error';
const UNIT_CLASS = 'ui-input min-h-11 w-20 shrink-0 px-2';

/** The value every server is given, in words. */
function shownValue(definition: HostSettingDefinition, value: number | null): string {
  return value === null
    ? `Deployment default (${formatSettingValue(definition, definition.default)})`
    : formatSettingValue(definition, value);
}

/** A saved value as it opens for editing: 7200 s as 2 h, nothing for the default. */
function startDraft(definition: HostSettingDefinition, saved: number | null): Draft {
  const unit = unitFor(definition, saved ?? definition.default);
  return { amount: saved === null ? '' : amountIn(saved, unit), unit };
}

/** What a draft saves: a value, null for the default, or why it cannot be saved. */
function draftValue(
  definition: HostSettingDefinition,
  draft: Draft,
): { value: number | null } | { error: string } {
  return draft.amount.trim() === ''
    ? { value: null }
    : parseSettingInput(definition, draft.amount, draft.unit);
}

/** What lowering a value cuts short, if anything. */
function shortening(
  definition: HostSettingDefinition,
  saved: number | null,
  next: number | null,
): string | null {
  const value = next ?? definition.default;
  return value < (saved ?? definition.default) ? shorteningEffect(definition, value) : null;
}

function reviewRow(
  definition: HostSettingDefinition,
  saved: number | null,
  next: number | null,
): ReviewRow {
  return {
    key: definition.key,
    label: definition.label,
    current: shownValue(definition, saved),
    next: shownValue(definition, next),
    nextHeading: next === null ? 'Default value' : undefined,
    note: shortening(definition, saved, next),
  };
}

/** The values set for every server, each with how far it has reached. */
export default function SandboxDefaults({
  definitions,
  values,
  servers,
  busy,
  onSave,
  onDiscard,
}: {
  definitions: HostSettingDefinition[];
  values: HostSettingValues;
  servers: NamedHost[];
  busy: boolean;
  onSave: OnSave;
  /** Told when Cancel discards the drafts of the section titled `section`. */
  onDiscard?: (section: string) => void;
}) {
  const [advancedPending, reportPending] = usePendingEditors();
  const sections = organizeSettings(definitions);
  const advanced = sections.filter((section) => section.advanced);
  const shared = { values, servers, busy, onSave, onDiscard };
  return (
    <div className="ui-card mt-6 p-4 sm:p-6">
      <h2 className="text-lg font-semibold tracking-tight text-foreground">Sandbox defaults</h2>
      <p className="mt-2 text-sm leading-6 text-secondary">
        Defaults for every server. Individual servers can override these values.
      </p>
      <div className="mt-4">
        {sections
          .filter((section) => !section.advanced)
          .map((section) => (
            <SectionEditor key={section.title} section={section} {...shared} />
          ))}
      </div>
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
            <SectionEditor
              key={section.title}
              section={section}
              {...shared}
              onPendingChange={reportPending}
            />
          ))}
        </AdvancedSettings>
      )}
    </div>
  );
}

/** One section of the defaults, edited and reviewed as a whole. */
function SectionEditor({
  section,
  values,
  servers,
  busy,
  onSave,
  onDiscard,
  onPendingChange,
}: {
  section: SettingsSectionOf;
  values: HostSettingValues;
  servers: NamedHost[];
  busy: boolean;
  onSave: OnSave;
  onDiscard?: (section: string) => void;
  /** Told while the section holds an unsaved change or an error, which must stay in view. */
  onPendingChange?: ReportPending;
}) {
  const [editing, setEditing] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const editButton = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const review = useReview<ReviewedChanges>();
  const headingId = `sandbox-defaults-${section.title.replace(/\W+/g, '-').toLowerCase()}`;
  const definitions = section.groups.flatMap((group) => group.definitions);
  const saved = (key: string) => values[key] ?? null;
  const changed = definitions.filter((definition) => {
    const draft = drafts[definition.key];
    if (!draft) return false;
    const next = draftValue(definition, draft);
    return !('value' in next) || next.value !== saved(definition.key);
  });
  useReportPending(
    section.title,
    editing && (changed.length > 0 || Object.values(errors).some(Boolean)),
    onPendingChange,
  );
  // The page reads the values again every 30 seconds. Once another
  // administrator has saved a setting the review shows, applying it would
  // overwrite a value the reviewer has not seen.
  const stale = Object.entries(review.review?.payload.current ?? {}).some(
    ([key, value]) => saved(key) !== value,
  );

  const close = () => {
    setDrafts({});
    setErrors({});
    setEditing(false);
  };
  const cancel = () => {
    close();
    onDiscard?.(section.title);
    requestAnimationFrame(() => editButton.current?.focus());
  };
  const prepare = () => {
    const changes: SandboxDefaultChanges = {};
    const current: SandboxDefaultChanges = {};
    const invalid: Record<string, string> = {};
    const rows: ReviewRow[] = [];
    for (const definition of changed) {
      const next = draftValue(definition, drafts[definition.key]);
      if ('error' in next) {
        invalid[definition.key] = next.error;
        continue;
      }
      changes[definition.key] = next.value;
      current[definition.key] = saved(definition.key);
      rows.push(reviewRow(definition, saved(definition.key), next.value));
    }
    setErrors(invalid);
    const firstInvalid = Object.keys(invalid)[0];
    if (firstInvalid) {
      document.getElementById(`host-setting-${firstInvalid}`)?.focus();
      return;
    }
    review.open(rows, { changes, current });
  };

  return (
    <div
      className={`mt-4 rounded-xl border bg-surface first:mt-0 ${editing ? 'border-accent/30 shadow-[0_0_0_3px_rgb(var(--ui-accent)/0.04)]' : 'border-border'}`}
    >
      <div className="flex min-h-14 items-center justify-between gap-4 rounded-t-xl border-b border-border/70 bg-surface-muted/45 px-4 py-2 sm:px-5">
        <div className="flex min-w-0 flex-wrap items-center gap-2.5">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-surface text-muted">
            <SettingsIcon kind="settings" />
          </span>
          <h3 id={headingId} className="text-sm font-semibold text-foreground">
            {section.title}
          </h3>
          {editing && <EditingBadge />}
        </div>
        <EditButton
          buttonRef={editButton}
          label={`Edit ${section.title}`}
          disabled={busy || editing}
          hidden={editing}
          onClick={() => {
            setEditing(true);
            requestAnimationFrame(() => form.current?.querySelector<HTMLElement>('input')?.focus());
          }}
        />
      </div>
      <form
        ref={form}
        noValidate
        aria-labelledby={headingId}
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy && changed.length) prepare();
        }}
      >
        <p className="px-4 pt-3 text-xs leading-5 text-secondary sm:px-5">{section.description}</p>
        {section.groups.map((group) => (
          <div key={group.title}>
            <h4 className="px-4 pt-4 text-sm font-semibold text-foreground sm:px-5">
              {group.title}
            </h4>
            {group.definitions.map((definition) => (
              <DefaultRow
                key={definition.key}
                definition={definition}
                values={values}
                servers={servers}
                editing={editing}
                busy={busy}
                draft={drafts[definition.key] ?? startDraft(definition, saved(definition.key))}
                error={errors[definition.key]}
                onDraft={(draft) => {
                  setDrafts((previous) => ({ ...previous, [definition.key]: draft }));
                  setErrors((previous) => ({ ...previous, [definition.key]: '' }));
                }}
              />
            ))}
          </div>
        ))}
        {editing && (
          <ReviewFooter
            subject={section.title}
            changed={changed.length}
            busy={busy}
            onCancel={cancel}
            onReview={(button) => {
              review.returnFocus.current = button;
            }}
          />
        )}
      </form>
      <OpenReview
        review={review}
        busy={busy}
        stale={stale && CHANGED_SINCE_REVIEW}
        description="Each server takes these values up from its next heartbeat, except where it sets its own. Check the values before applying."
        save={({ changes }) => onSave(changes, section.title)}
        onSaved={close}
        focusAfter={editButton}
      />
    </div>
  );
}

/** One setting: what it is, how far its value has reached, and the value or its editor. */
function DefaultRow({
  definition,
  values,
  servers,
  editing,
  busy,
  draft,
  error,
  onDraft,
}: {
  definition: HostSettingDefinition;
  values: HostSettingValues;
  servers: NamedHost[];
  editing: boolean;
  busy: boolean;
  draft: Draft;
  error: string | undefined;
  onDraft: (draft: Draft) => void;
}) {
  const id = `host-setting-${definition.key}`;
  const saved = values[definition.key] ?? null;
  const names = new Map(servers.map(({ name, host }) => [host.host, name] as const));
  const rollout = rolloutText(
    definition,
    values,
    servers.map(({ host }) => host),
    (host) => names.get(host.host) ?? host.host,
  );
  return (
    <div className="grid items-start gap-3 border-b border-border/60 px-4 py-4 last:border-b-0 sm:px-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] lg:gap-8">
      <div className="min-w-0">
        <p id={`${id}-label`} className="text-sm font-medium text-foreground">
          {definition.label}
        </p>
        <SettingHelp
          id={`${id}-help`}
          text={definition.description}
          guide={definition.guide}
          about={definition.label}
          className="mt-1 break-words text-xs leading-5 text-secondary"
        />
        <p className="mt-1 text-xs leading-5 text-secondary">{rollout}</p>
      </div>
      <div className="min-w-0">
        {editing ? (
          <AmountEditor
            id={id}
            definition={definition}
            saved={saved}
            draft={draft}
            error={error}
            busy={busy}
            onDraft={onDraft}
          />
        ) : (
          <div
            id={id}
            tabIndex={-1}
            aria-labelledby={`${id}-label`}
            aria-describedby={definition.description ? `${id}-help` : undefined}
            className="ui-focus-ring rounded-lg bg-surface-muted/70 px-3 py-2 text-[13px] leading-6 tabular-nums text-foreground"
          >
            {shownValue(definition, saved)}
          </div>
        )}
      </div>
    </div>
  );
}

/**
 * An amount and its unit: 8 h, not 28800. Sent in the setting's own seconds,
 * MiB or millicores. Emptied, the setting goes back to the deployment default.
 */
function AmountEditor({
  id,
  definition,
  saved,
  draft,
  error,
  busy,
  onDraft,
}: {
  id: string;
  definition: HostSettingDefinition;
  saved: number | null;
  draft: Draft;
  error: string | undefined;
  busy: boolean;
  onDraft: (draft: Draft) => void;
}) {
  const label = `${definition.label} for all servers`;
  const units = inputUnits(definition);
  const typed = draftValue(definition, draft);
  const effect = 'value' in typed ? shortening(definition, saved, typed.value) : null;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <input
          id={id}
          name="value"
          type="number"
          inputMode={units.length > 0 ? 'decimal' : 'numeric'}
          step="any"
          value={draft.amount}
          onChange={(event) => onDraft({ ...draft, amount: event.target.value })}
          placeholder={amountIn(definition.default, draft.unit)}
          aria-label={label}
          aria-invalid={!!error}
          aria-describedby={error ? `${id}-error` : `${id}-note`}
          disabled={busy}
          className={INPUT_CLASS}
        />
        {units.length > 0 && (
          <Select
            aria-label={`${label} unit`}
            // With no unit chosen yet, the field shows the first, as a native select did.
            value={draft.unit ?? units[0]}
            onValueChange={(unit) => onDraft({ ...draft, unit })}
            disabled={busy}
            className={UNIT_CLASS}
            options={units.map((option) => ({ value: option, label: option }))}
          />
        )}
        {draft.amount !== '' && (
          <button
            type="button"
            disabled={busy}
            onClick={() => onDraft({ ...draft, amount: '' })}
            className="ui-button ui-button-ghost min-h-11 text-xs"
          >
            Use deployment default
          </button>
        )}
      </div>
      {error ? (
        <p id={`${id}-error`} role="alert" className="mt-2 text-xs leading-5 text-status-error">
          {error}
        </p>
      ) : (
        <p
          id={`${id}-note`}
          className={`mt-2 text-xs leading-5 ${effect ? 'text-status-warning' : 'text-secondary'}`}
        >
          {effect ??
            (draft.amount === ''
              ? `Empty: the deployment default, ${formatSettingValue(definition, definition.default)}.`
              : `Default: ${formatSettingValue(definition, definition.default)}.`)}
        </p>
      )}
    </>
  );
}
