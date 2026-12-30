'use client';

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type InputHTMLAttributes,
  type ReactNode,
} from 'react';

import { getErrorMessage } from '@/lib/utils/errors';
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
  read: (signal?: AbortSignal) => Promise<{ defaults: Defaults }>;
  write: (defaults: Defaults) => Promise<{ defaults: Defaults }>;
  durationProblem: (hours: number) => string | null;
  children: (editor: DefaultsEditor<Defaults>) => ReactNode;
}) {
  const title = `${name} defaults`;
  const [saved, setSaved] = useState<Defaults | null>(null);
  const [draft, setDraft] = useState<Defaults | null>(null);
  const [nodeTypes, setNodeTypes] = useState('');
  const [error, setError] = useState<string | null>(null);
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

  const show = useCallback((defaults: Defaults) => {
    setSaved(defaults);
    setDraft(defaults);
    setNodeTypes(defaults.node_types.join('\n'));
  }, []);

  const load = useCallback(
    async (signal?: AbortSignal) => {
      setError(null);
      try {
        const { defaults } = await read(signal);
        if (!signal?.aborted) show(defaults);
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
  const changes = draft && saved ? changedRows(fields, saved, draft) : [];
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
    setError(problem);
    if (!problem) review.open(changes, draft);
  }

  async function save(defaults: Defaults): Promise<ReviewOutcome> {
    setError(null);
    setNotice(null);
    try {
      show((await write(defaults)).defaults);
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
