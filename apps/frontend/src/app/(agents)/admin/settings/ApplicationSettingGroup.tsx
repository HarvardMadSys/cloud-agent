'use client';

import { useEffect, useId, useRef, useState, type ReactNode } from 'react';

import { Select } from '@/components/ui/Select';
import {
  MENU_ACTIONS,
  MENU_POSITIONED,
  MENU_ROW_DESTRUCTIVE,
  menuRowClass,
} from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import { SuggestionInput } from '@/components/ui/SuggestionInput';
import type { AdminSettingDefinition } from '@/lib/api/adminSettings';

import { useReportPending } from '../SettingsSection';
import type { ApplicationSettingsState } from './ApplicationSettings';
import {
  afterEdit,
  afterReset,
  placeRefusals,
  withRefusal,
  withoutRefusalOf,
  type Changes,
  type Refused,
  type Review,
} from './settingRefusals';
import { CHANGED_SINCE_REVIEW, ReviewChangesDialog, type ReviewRow } from './ReviewChangesDialog';
import { EditButton, EditingBadge, ReviewFooter } from './ReviewedEditing';
import {
  ISSUER_KEY,
  IssuerChangeImpact,
  unlinkedIssuer,
  useProviderLinks,
} from './IssuerChangeImpact';
import { SettingHelp } from './SettingHelp';
import { SettingsIcon } from './SettingsIcon';
import { secretsToEnterAgain } from './settingSecrets';
import { namedOptions, parseValue, valueLabel } from './settingValues';
import { WEB_APP_URL, webAppUrlWarning } from './webAppUrl';

const INPUT_CLASS =
  'ui-input min-h-11 w-full disabled:cursor-not-allowed disabled:opacity-50 aria-[invalid=true]:border-status-error';
const BUTTON_CLASS = 'ui-button ui-button-secondary min-h-11';
const GITHUB_APP_PRIVATE_KEY = 'github_app_private_key';

/**
 * Describe precedence from the saved snapshot without claiming every process
 * has applied that snapshot or that a mounted file is readable.
 */
function keySourceNote(key: string, configured: boolean): string {
  return key === GITHUB_APP_PRIVATE_KEY && configured
    ? ' A saved key is configured and takes precedence over a mounted key when applied.'
    : '';
}

/** A change's value saved now, and the value applying it saves (a reset saves the default). */
function savedAndNext(review: Review, definition: AdminSettingDefinition) {
  return {
    current: review.snapshot.values[definition.key] ?? definition.default,
    next: review.changes[definition.key] ?? definition.default,
  };
}

/** The saved issuer whose provider links the review's change of the Issuer unlinks, if any. */
function unlinkedByReview(review: Review): string | null {
  const definition = review.snapshot.definitions.find((field) => field.key === ISSUER_KEY);
  if (!definition || !(ISSUER_KEY in review.changes)) return null;
  const { current, next } = savedAndNext(review, definition);
  return unlinkedIssuer(ISSUER_KEY, current, next);
}

/**
 * A review's changes as the dialog shows them: each field's current value and
 * the new one. `issuerNote` goes under a change of the Issuer that unlinks.
 */
function reviewRows(review: Review, issuerNote: ReactNode): ReviewRow[] {
  return Object.entries(review.changes).flatMap(([key, value]) => {
    const definition = review.snapshot.definitions.find((field) => field.key === key);
    if (!definition) return [];
    const { current, next } = savedAndNext(review, definition);
    return [
      {
        key,
        label: definition.label,
        current: definition.secret
          ? review.snapshot.secret_configured[key]
            ? 'Configured · hidden'
            : 'Not configured'
          : valueLabel(key, current) || '(empty)',
        next: definition.secret
          ? value === null
            ? 'Not configured — secret will be cleared'
            : 'New secret · hidden'
          : valueLabel(key, next) || '(empty) — this setting will be cleared',
        nextHeading: value === null ? 'Default value' : undefined,
        note: key === WEB_APP_URL ? webAppUrlWarning(next) : key === ISSUER_KEY ? issuerNote : null,
      },
    ];
  });
}

function ReviewChanges({
  review,
  settings,
  refusal,
  onClose,
  onConfirm,
  returnFocus,
}: {
  review: Review;
  settings: ApplicationSettingsState;
  /** Why the server refused applying this review. */
  refusal: string | null;
  onClose: () => void;
  onConfirm: () => void;
  returnFocus: React.RefObject<HTMLElement>;
}) {
  // A newer read means settings were saved since the review opened.
  const stale = !!settings.snapshot && settings.snapshot.revision !== review.snapshot.revision;
  const reset = review.reset;
  const unlinked = unlinkedByReview(review);
  const links = useProviderLinks(unlinked);
  return (
    <ReviewChangesDialog
      rows={reviewRows(review, unlinked ? <IssuerChangeImpact {...links} /> : null)}
      busy={settings.busy}
      held={links.counting}
      onClose={onClose}
      onConfirm={onConfirm}
      returnFocus={returnFocus}
      reset={!!reset}
      title={reset ? (reset.secret ? 'Clear saved secret?' : 'Restore default value?') : undefined}
      description={
        reset?.secret
          ? 'This removes the saved credential. Features that use it may stop working until a new credential is configured.'
          : 'These changes apply across the deployment after settings synchronize. Check the values before applying.'
      }
      confirmLabel={reset ? (reset.secret ? 'Clear secret' : 'Restore default') : undefined}
      stale={stale ? CHANGED_SINCE_REVIEW : null}
      refusal={refusal}
    />
  );
}

/** The per-field overflow action; a real menu with shared dismissal and keys. */
export function FieldActionsMenu({
  label,
  actionLabel,
  actionText,
  disabled,
  onAction,
}: {
  label: string;
  actionLabel: string;
  actionText: string;
  disabled: boolean;
  onAction: (trigger: HTMLButtonElement) => void;
}) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const popup = usePopupMenu({
    open,
    onOpenChange: setOpen,
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 208, maxWidth: 260, preferredHeight: 80, maxHeight: 240 },
  });
  return (
    <div className="relative shrink-0">
      <button
        ref={trigger}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        disabled={disabled}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={popup.triggerKeyDown}
        className="ui-button ui-button-ghost flex h-11 w-11 items-center justify-center text-lg"
      >
        ···
      </button>
      {open ? (
        <div
          ref={menu}
          id={id}
          role="menu"
          aria-label={label}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-52`}
          onKeyDown={popup.onKeyDown}
        >
          <button
            type="button"
            role="menuitem"
            tabIndex={-1}
            disabled={disabled}
            className={disabled ? menuRowClass({ disabled: true }) : MENU_ROW_DESTRUCTIVE}
            aria-label={actionLabel}
            onClick={() => {
              if (!trigger.current) return;
              setOpen(false);
              onAction(trigger.current);
              trigger.current.focus();
            }}
          >
            {actionText}
          </button>
        </div>
      ) : null}
    </div>
  );
}

/** What the page warns about a field's value, if anything: a Web app URL on another origin. */
function fieldWarning(key: string, value: string): string | null {
  return key === WEB_APP_URL ? webAppUrlWarning(value) : null;
}

function FieldWarning({ id, warning }: { id: string; warning: string | null }) {
  if (!warning) return null;
  return (
    <p id={`${id}-warning`} className="mt-2 break-words text-xs leading-5 text-status-warning">
      {warning}
    </p>
  );
}

/** The field's help, warning and error, each when it has one. */
function describedBy(
  id: string,
  help: string,
  error: string | undefined,
  warning: string | null = null,
): string | undefined {
  return (
    [help && `${id}-help`, warning && `${id}-warning`, error && `${id}-error`]
      .filter(Boolean)
      .join(' ') || undefined
  );
}

/** A dropdown's options: named choices, or the server's own with any unlisted value kept. */
function selectOptions(field: AdminSettingDefinition, value: string, saved: string) {
  const named = namedOptions(field.key, saved);
  if (named || !field.choices?.length) return named;
  return [
    ...(field.choices.includes(value) ? [] : [{ value, label: value }]),
    ...field.choices.map((choice) => ({ value: choice, label: choice || '(empty)' })),
  ];
}

/** A model id is one token, so the free-text line toggle stays off it, as off a dropdown. */
function offersMultiline(field: AdminSettingDefinition, showInput: boolean): boolean {
  return (
    showInput && field.kind === 'string' && !field.choices?.length && !namedOptions(field.key, '')
  );
}

export function ApplicationSettingGroup({
  title,
  fields,
  settings,
  onPendingChange,
}: {
  title: string;
  fields: AdminSettingDefinition[];
  settings: ApplicationSettingsState;
  /** Told while the editor holds an unsaved change or an error, which must stay in view. */
  onPendingChange?: (title: string, pending: boolean) => void;
}) {
  const { snapshot, saved, busy, save, isSettingVisible, setGoverningDraft, clearGoverningDrafts } =
    settings;
  const [editing, setEditing] = useState(false);
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [replacing, setReplacing] = useState<Record<string, boolean>>({});
  const [multiline, setMultiline] = useState<Record<string, boolean>>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [review, setReview] = useState<Review | null>(null);
  // Why the server last refused each save of this group (of its drafts, or of
  // one field's default), kept until an edit or a save answers it. A refresh
  // does not, nor does a save or a refusal of something else.
  const [refusals, setRefusals] = useState<Refused[]>([]);
  const previousSaved = useRef(saved);
  const editButton = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const form = useRef<HTMLFormElement>(null);
  const groupId = useId();
  const incoming = (field: AdminSettingDefinition) =>
    field.secret ? '' : String(snapshot?.values[field.key] ?? field.default);
  // Fields of an unselected provider or a disabled feature are not shown. Their
  // drafts are kept for switching back, but never counted or submitted.
  const shown = fields.filter((field) => isSettingVisible(field.key));
  const changed = shown.filter(
    (field) =>
      !field.read_only && drafts[field.key] !== undefined && drafts[field.key] !== incoming(field),
  );
  const { reviewRefusal, fieldErrors, groupRefusals } = placeRefusals(errors, refusals, review);
  useReportPending(
    title,
    editing && (changed.length > 0 || shown.some((field) => fieldErrors[field.key])),
    onPendingChange,
  );

  // A save can also update a related field in another group (for example an S3 URI's prefix).
  // Clear only those drafts; all unrelated edits survive saves and category navigation.
  useEffect(() => {
    const keys = Object.keys(saved).filter((key) => saved[key] !== previousSaved.current[key]);
    previousSaved.current = saved;
    if (!keys.length) return;
    for (const setter of [setDrafts, setErrors]) {
      setter((previous) =>
        Object.fromEntries(Object.entries(previous).filter(([key]) => !keys.includes(key))),
      );
    }
    setReplacing((previous) =>
      Object.fromEntries(Object.entries(previous).filter(([key]) => !keys.includes(key))),
    );
  }, [saved]);

  useEffect(() => {
    if (!editing || !changed.length) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [editing, changed.length]);

  const cancel = () => {
    setDrafts({});
    setReplacing({});
    setMultiline({});
    setErrors({});
    setRefusals([]);
    clearGoverningDrafts(fields.map((field) => field.key));
    setEditing(false);
    requestAnimationFrame(() => editButton.current?.focus());
  };

  const prepare = () => {
    if (busy || !changed.length || !snapshot) return;
    const changes: Changes = {};
    let invalid: Record<string, string> = {};
    for (const field of changed) {
      const parsed = parseValue(field, drafts[field.key]);
      if ('error' in parsed) invalid[field.key] = parsed.error;
      else changes[field.key] = parsed.value;
    }
    invalid = { ...secretsToEnterAgain(shown, changes, snapshot), ...invalid };
    setErrors(invalid);
    if (Object.keys(invalid).length) {
      document.getElementById(`application-setting-${Object.keys(invalid)[0]}`)?.focus();
      return;
    }
    setReview({ changes, snapshot });
  };

  const apply = async () => {
    if (!review || busy) return;
    const notice = review.reset
      ? `${review.reset.label} ${review.reset.secret ? 'cleared.' : 'restored to its default.'}`
      : `${title} settings saved.`;
    setRefusals((previous) => withoutRefusalOf(previous, review));
    const { saved, refusal: refused } = await save(
      review.changes,
      notice,
      review.snapshot.revision,
    );
    if (saved) {
      if (review.reset) {
        const { key } = review.reset;
        const drafted = new Set(changed.map((field) => field.key));
        setRefusals((previous) => afterReset(previous, key, drafted));
      } else {
        returnFocus.current = editButton.current;
        cancel();
      }
      setReview(null);
    } else if (refused) {
      // The review says it; once it closes, the field it names does.
      const setting = shown.some((field) => field.key === refused.setting) ? refused.setting : null;
      setRefusals((previous) =>
        withRefusal(previous, { message: refused.message, setting, review }),
      );
    }
  };

  // Back to editing from a refused review lands on the field it named, which then says why.
  const closeReview = () => {
    const setting = refusals.find((refusal) => refusal.review === review)?.setting;
    if (setting) returnFocus.current = document.getElementById(`application-setting-${setting}`);
    setReview(null);
  };

  return (
    <div
      hidden={!shown.length}
      className={`mt-4 rounded-xl border bg-surface first:mt-0 ${editing ? 'border-accent/30 shadow-[0_0_0_3px_rgb(var(--ui-accent)/0.04)]' : 'border-border'}`}
    >
      <div className="flex min-h-14 items-center justify-between gap-4 rounded-t-xl border-b border-border/70 bg-surface-muted/45 px-4 py-2 sm:px-5">
        <div className="flex min-w-0 flex-wrap items-center gap-2.5">
          <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg border border-border/70 bg-surface text-muted">
            <SettingsIcon
              kind={
                fields.some((field) => field.secret)
                  ? 'lock'
                  : fields.some((field) => /url|uri/.test(field.key))
                    ? 'link'
                    : 'settings'
              }
            />
          </span>
          <h4 id={groupId} className="text-sm font-semibold text-foreground">
            {title}
          </h4>
          {editing && <EditingBadge />}
        </div>
        <EditButton
          buttonRef={editButton}
          label={`Edit ${title} settings`}
          disabled={busy || editing || shown.every((field) => field.read_only)}
          hidden={editing}
          onClick={() => {
            setEditing(true);
            requestAnimationFrame(() =>
              form.current
                ?.querySelector<HTMLElement>(
                  'input:not([type="checkbox"]):not([type="hidden"]), [role="combobox"], textarea, [data-replace]',
                )
                ?.focus(),
            );
          }}
        />
      </div>
      <form
        ref={form}
        noValidate
        aria-labelledby={groupId}
        onSubmit={(event) => {
          event.preventDefault();
          prepare();
        }}
      >
        {shown.map((field) => {
          const key = field.key;
          const id = `application-setting-${key}`;
          const configured = snapshot?.secret_configured[key] ?? false;
          const editable = editing && !field.read_only;
          const showInput = editable && (!field.secret || replacing[key]);
          const value = drafts[key] ?? incoming(field);
          const options = selectOptions(field, value, incoming(field));
          const error = fieldErrors[key];
          // A setting with nothing to add to its label shows no help line.
          const help = `${field.description}${keySourceNote(key, configured)}`.trim();
          // Said beside the value as saved, and as typed while editing.
          const warning = fieldWarning(key, value);
          const change = (next: string) => {
            setDrafts((previous) => {
              const updated = { ...previous };
              if (next === incoming(field)) delete updated[key];
              else updated[key] = next;
              return updated;
            });
            setErrors((previous) => ({ ...previous, [key]: '' }));
            // An edit answers a refusal of this field or its reset, or of the group as a whole.
            setRefusals((previous) => afterEdit(previous, key));
            setGoverningDraft(key, next === incoming(field) ? undefined : next);
          };
          const fieldProps = {
            id,
            name: key,
            value,
            disabled: busy,
            'aria-invalid': !!error,
            'aria-describedby': describedBy(id, help, error, warning),
            className: INPUT_CLASS,
          };
          const selectProps = { ...fieldProps, onValueChange: change };
          const inputProps = {
            ...fieldProps,
            onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
              change(event.target.value),
          };
          return (
            <div
              key={key}
              className="grid items-start gap-3 border-b border-border/60 px-4 py-4 last:border-b-0 sm:px-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.05fr)] lg:gap-8"
            >
              <div className="min-w-0">
                <label
                  id={`${id}-label`}
                  htmlFor={showInput ? id : undefined}
                  className="text-sm font-medium text-foreground"
                >
                  {field.label}
                </label>
                <SettingHelp
                  id={`${id}-help`}
                  text={help}
                  guide={field.guide}
                  about={field.label}
                  className="mt-1 break-words text-xs leading-5 text-secondary"
                />
                {editable && !field.secret && (
                  <p className="mt-2 break-words text-xs text-secondary">
                    Default: {valueLabel(key, field.default) || '(empty)'}
                  </p>
                )}
              </div>
              <div className="min-w-0">
                <div className="flex items-start gap-2">
                  <div className="min-w-0 flex-1">
                    {!showInput ? (
                      <div
                        id={id}
                        tabIndex={-1}
                        aria-labelledby={`${id}-label`}
                        aria-describedby={describedBy(id, help, error, warning)}
                        className={`ui-focus-ring whitespace-pre-wrap break-words rounded-lg text-[13px] leading-6 text-foreground [overflow-wrap:anywhere] ${field.secret ? 'py-1' : 'bg-surface-muted/70 px-3 py-2 font-mono'}`}
                      >
                        {field.secret ? (
                          <span
                            className={`inline-flex items-center gap-2 rounded-full px-2.5 py-1 text-xs font-medium ${configured ? 'bg-status-success/10 text-status-success' : 'bg-surface-muted text-muted'}`}
                          >
                            <span
                              aria-hidden="true"
                              className="h-1.5 w-1.5 rounded-full bg-current"
                            />
                            {configured ? 'Configured · value hidden' : 'Not configured'}
                          </span>
                        ) : (
                          valueLabel(key, snapshot?.values[key] ?? field.default) || (
                            <span className="text-muted">Not set</span>
                          )
                        )}
                        {field.read_only && (
                          <span className="ml-2 text-xs text-secondary">Read only</span>
                        )}
                      </div>
                    ) : field.kind === 'boolean' ? (
                      <Select
                        {...selectProps}
                        options={[
                          { value: 'true', label: 'Enabled' },
                          { value: 'false', label: 'Disabled' },
                        ]}
                      />
                    ) : options ? (
                      <Select {...selectProps} options={options} />
                    ) : field.kind === 'string' && (multiline[key] ?? value.includes('\n')) ? (
                      <textarea
                        {...inputProps}
                        rows={4}
                        autoComplete="off"
                        spellCheck={false}
                        className={`${INPUT_CLASS} resize-y`}
                      />
                    ) : (
                      <SuggestionInput
                        {...inputProps}
                        type={
                          field.secret ? 'password' : field.kind === 'string' ? 'text' : 'number'
                        }
                        autoComplete={field.secret ? 'new-password' : 'off'}
                        spellCheck={false}
                        step={field.kind === 'integer' ? 1 : 'any'}
                        min={field.minimum}
                        max={field.maximum}
                        placeholder={field.secret ? 'Enter new secret' : undefined}
                        suggestions={null}
                      />
                    )}
                  </div>
                  {editable && (
                    <FieldActionsMenu
                      label={`More actions for ${field.label}`}
                      actionLabel={`${field.secret ? 'Clear' : 'Restore default for'} ${field.label}`}
                      actionText={field.secret ? 'Clear secret…' : 'Restore default…'}
                      disabled={busy || (field.secret && !configured)}
                      onAction={(trigger) => {
                        if (!snapshot) return;
                        returnFocus.current = trigger;
                        setReview({ changes: { [key]: null }, reset: field, snapshot });
                      }}
                    />
                  )}
                </div>
                {editable && field.secret && !replacing[key] && (
                  <button
                    data-replace
                    type="button"
                    disabled={busy}
                    className={`${BUTTON_CLASS} mt-2`}
                    aria-label={`${configured ? 'Replace' : 'Set'} ${field.label}`}
                    onClick={() => {
                      setReplacing((previous) => ({ ...previous, [key]: true }));
                      requestAnimationFrame(() => document.getElementById(id)?.focus());
                    }}
                  >
                    {configured ? 'Replace secret' : 'Set secret'}
                  </button>
                )}
                {offersMultiline(field, showInput) && (
                  <label className="mt-2 flex min-h-9 cursor-pointer items-center gap-2 text-xs text-secondary">
                    <input
                      type="checkbox"
                      checked={multiline[key] ?? value.includes('\n')}
                      disabled={busy}
                      onChange={(event) =>
                        setMultiline((previous) => ({ ...previous, [key]: event.target.checked }))
                      }
                      aria-label={`Use multiple lines for ${field.label}`}
                      className="ui-focus-ring h-4 w-4 rounded accent-accent"
                    />
                    Multiple lines
                  </label>
                )}
                <FieldWarning id={id} warning={warning} />
                {error && (
                  <p
                    id={`${id}-error`}
                    role="alert"
                    className="mt-2 whitespace-pre-line text-sm text-status-error"
                  >
                    {error}
                  </p>
                )}
              </div>
            </div>
          );
        })}
        {groupRefusals.map(({ key, message }) => (
          <p
            key={key}
            role="alert"
            className="break-words px-4 py-3 text-sm text-status-error sm:px-5"
          >
            {message}
          </p>
        ))}
        {editing && (
          <ReviewFooter
            subject={title}
            changed={changed.length}
            busy={busy}
            onCancel={cancel}
            onReview={(button) => {
              returnFocus.current = button;
            }}
          />
        )}
      </form>
      {review && (
        <ReviewChanges
          review={review}
          settings={settings}
          refusal={reviewRefusal}
          onClose={closeReview}
          onConfirm={() => void apply()}
          returnFocus={returnFocus}
        />
      )}
    </div>
  );
}
