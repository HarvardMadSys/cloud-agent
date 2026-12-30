'use client';

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type InputHTMLAttributes,
  type ReactNode,
} from 'react';

import type { SavedDefaults } from '@/lib/api/compute';
import { APIError, getErrorMessage } from '@/lib/utils/errors';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { LoadingLine } from '@/components/ui/LoadingLine';
import { SECTION_HEADING } from '@/components/ui/Section';

import { HeadingAbout } from '../console';
import { providerSettingsSection } from '../hosts/ComputeCredentials';
import { parseStringList } from '../hosts/compute-ui';
import { accessDenied } from '../shared';
import type { ReviewOutcome } from './ReviewChangesDialog';
import { CardHeading, OpenReview, ReviewFooter, useReview } from './ReviewedEditing';
import { FieldsLocked, useFieldsLocked } from './fieldsLocked';
import { changedRows, type ReviewField } from './reviewRows';
import { FieldRow, NOTICE, NOTICE_MUTED, SETTING_GROUP, SETTINGS_VIEW } from './settingRows';
import { useAddressedControl } from './useAddressedControl';

const INPUT = 'ui-input w-full';

export interface ProviderDefaultsProps {
  onAccessDenied?: (cause: unknown) => void;
  /** After a save, so forms that start from these defaults can read them again. */
  onSaved?: () => void;
}

export interface DefaultsEditor<Defaults> {
  draft: Defaults;
  edit: (update: Partial<Defaults>) => void;
  /** What a changed field still has saved, by the label the review names it with. */
  was: (label: string) => ReactNode;
  /** The preferred node types as typed. */
  nodeTypes: string;
  editNodeTypes: (text: string) => void;
}

/** A provider's defaults for new servers: one card, edited and reviewed as a whole. */
export function ProviderDefaults<Defaults extends { duration: number; node_types: string[] }>({
  provider,
  name,
  about,
  reviewDescription,
  savedNotice,
  fields,
  read,
  write,
  durationProblem,
  onAccessDenied,
  onSaved,
  children,
}: ProviderDefaultsProps & {
  provider: string;
  name: string;
  about: string;
  reviewDescription: string;
  savedNotice: string;
  /** In the order the card shows them. */
  fields: ReviewField<Defaults>[];
  read: (signal?: AbortSignal) => Promise<SavedDefaults<Defaults>>;
  /** Refused as a conflict where another administrator changed one since `revision`. */
  write: (defaults: Defaults, revision: number) => Promise<SavedDefaults<Defaults>>;
  durationProblem: (hours: number) => string | null;
  children: (editor: DefaultsEditor<Defaults>) => ReactNode;
}) {
  const title = `${name} defaults`;
  const [saved, setSaved] = useState<SavedDefaults<Defaults> | null>(null);
  const [draft, setDraft] = useState<Defaults | null>(null);
  const [nodeTypes, setNodeTypes] = useState('');
  const [error, setError] = useState<string | null>(null);
  /** Why the open review cannot be applied: what it shows as current has changed. */
  const [conflict, setConflict] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const editButton = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  const review = useReview<Defaults>();
  const busy = review.applying;

  const fail = useCallback(
    (cause: unknown) => {
      if (accessDenied(cause)) onAccessDenied?.(cause);
      else setError(getErrorMessage(cause));
    },
    [onAccessDenied],
  );

  const show = useCallback((next: SavedDefaults<Defaults>) => {
    setSaved(next);
    setDraft(next.defaults);
    setNodeTypes(next.defaults.node_types.join('\n'));
  }, []);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setError(null);
      try {
        const next = await read(signal);
        if (!signal?.aborted) show(next);
      } catch (cause) {
        if (!signal?.aborted) fail(cause);
      }
    },
    [read, fail, show],
  );

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const edit = (update: Partial<Defaults>) =>
    setDraft((current) => current && { ...current, ...update });
  const changes = draft && saved ? changedRows(fields, saved.defaults, draft) : [];
  useAddressedControl(providerSettingsSection(provider), {
    ready: draft !== null,
    open: () => setEditing(true),
    provider,
  });

  function cancel() {
    if (saved) show(saved);
    setError(null);
    setEditing(false);
    requestAnimationFrame(() => editButton.current?.focus());
  }

  function prepare() {
    if (!draft || busy) return;
    const problem = durationProblem(draft.duration);
    setConflict(null);
    setError(problem);
    if (!problem) review.open(changes, draft);
  }

  /**
   * Another administrator saved first. What is saved now is read, and of the draft only the fields
   * this one changed are kept: the rest would undo the other's change.
   */
  async function rebase(edited: Defaults, from: SavedDefaults<Defaults>) {
    const next = await read();
    const kept = Object.fromEntries(
      changedRows(fields, from.defaults, edited).map(({ key }) => [
        key,
        edited[key as keyof Defaults],
      ]),
    ) as Partial<Defaults>;
    setSaved(next);
    setDraft({ ...next.defaults, ...kept });
    if (!kept.node_types) setNodeTypes(next.defaults.node_types.join('\n'));
    const message = `Another administrator changed the ${title}. What is saved now is shown, with your changes kept. Review them again.`;
    setConflict(message);
    setError(message);
  }

  async function save(defaults: Defaults): Promise<ReviewOutcome> {
    if (!saved) return { saved: false };
    setError(null);
    setNotice(null);
    try {
      try {
        show(await write(defaults, saved.revision));
      } catch (cause) {
        if (!(cause instanceof APIError) || cause.code !== 'revision_conflict') throw cause;
        await rebase(defaults, saved);
        return { saved: false };
      }
      setNotice(savedNotice);
      onSaved?.();
      return { saved: true };
    } catch (cause) {
      fail(cause);
      return accessDenied(cause)
        ? { saved: false }
        : { saved: false, refusal: getErrorMessage(cause) };
    }
  }

  return (
    <div id={providerSettingsSection(provider)} className={`${SETTING_GROUP} scroll-mt-6`}>
      <CardHeading
        editing={editing}
        canEdit={draft !== null}
        busy={busy}
        editLabel={`Edit ${title}`}
        editButton={editButton}
        onEdit={() => {
          setEditing(true);
          requestAnimationFrame(() => form.current?.querySelector<HTMLElement>('input')?.focus());
        }}
      >
        <HeadingAbout name={title} about={about}>
          <h2 className={SECTION_HEADING}>{title}</h2>
        </HeadingAbout>
      </CardHeading>
      {error && (
        <RetryNotice
          className={NOTICE}
          message={error}
          label="Retry"
          onRetry={draft ? undefined : () => void load()}
        />
      )}
      {notice && (
        <p role="status" className={NOTICE_MUTED}>
          {notice}
        </p>
      )}
      {!draft && !error && <LoadingLine className={NOTICE}>Loading {title}…</LoadingLine>}
      {draft && (
        <form
          ref={form}
          className="mt-5"
          onSubmit={(event) => {
            event.preventDefault();
            prepare();
          }}
        >
          <FieldsLocked
            when={busy || !editing}
            className={`space-y-6 ${editing ? '' : SETTINGS_VIEW}`}
          >
            {children({
              draft,
              edit,
              was: (label) => changes.find((row) => row.label === label)?.current,
              nodeTypes,
              editNodeTypes: (text) => {
                setNodeTypes(text);
                setDraft((current) => current && { ...current, node_types: parseStringList(text) });
              },
            })}
          </FieldsLocked>
          {editing && (
            <ReviewFooter
              subject={title}
              changed={changes.length}
              busy={busy}
              onCancel={cancel}
              onReview={(button) => {
                review.returnFocus.current = button;
              }}
            />
          )}
        </form>
      )}
      <OpenReview
        review={review}
        description={reviewDescription}
        stale={conflict}
        save={save}
        onSaved={() => setEditing(false)}
        focusAfter={editButton}
      />
    </div>
  );
}

/** One text or number field of a card. */
export function DefaultField({
  label,
  about,
  was,
  onValue,
  ...input
}: {
  label: string;
  about?: ReactNode;
  was: DefaultsEditor<never>['was'];
  onValue: (value: string) => void;
} & Omit<InputHTMLAttributes<HTMLInputElement>, 'about'>) {
  const locked = useFieldsLocked();
  return (
    <FieldRow label={label} about={about} was={was(label)}>
      <input
        className={INPUT}
        disabled={locked}
        onChange={(event) => onValue(event.target.value)}
        {...input}
      />
    </FieldRow>
  );
}

export const NODE_TYPES_LABEL = 'Preferred node types (top to bottom)';

export function NodeTypesField<Defaults>({
  editor,
  name,
  rows,
  about,
}: {
  editor: DefaultsEditor<Defaults>;
  /** The field's accessible name. */
  name: string;
  rows: number;
  about: string;
}) {
  const locked = useFieldsLocked();
  return (
    <FieldRow label={NODE_TYPES_LABEL} about={about} was={editor.was(NODE_TYPES_LABEL)}>
      <textarea
        aria-label={name}
        className={`${INPUT} font-mono`}
        rows={rows}
        spellCheck={false}
        disabled={locked}
        value={editor.nodeTypes}
        onChange={(event) => editor.editNodeTypes(event.target.value)}
      />
    </FieldRow>
  );
}
