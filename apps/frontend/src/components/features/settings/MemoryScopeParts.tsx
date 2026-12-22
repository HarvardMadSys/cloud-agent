'use client';

// The pieces of a memory scope's panel that hold no scope of their own: the
// group before the scope is read, the row for a new memory, the question
// before clearing, and one saved memory with its editor and its question
// before deleting.

import { ErrorText } from '@/components/ui/ErrorText';
import { useId, useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import type { AgentMemory } from '@/lib/api/agentMemory';
import type { TranslationKey } from '@/lib/i18n/translate';
import { PencilIcon, TrashIcon } from './icons';
import { SettingsGroup, SettingsRow } from './layout';

const CONTENT_LIMIT = 240;

// A control is marked aria-disabled while a change is sent, not disabled: a
// browser takes focus from a disabled control, and that is often the one just
// pressed. A press then does nothing. It looks as a disabled one would.
export const BUSY = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50';

// Buttons in a row: compact with a mouse, a full target under a finger.
export const ROW_BUTTON = 'min-h-8 [@media(pointer:coarse)]:min-h-11';
const ROW_ICON_BUTTON = `${ROW_BUTTON} min-w-8 [@media(pointer:coarse)]:min-w-11`;

/** Who wrote a memory, as the owner reads it under the memory. */
const ORIGIN_LABEL: Record<AgentMemory['origin'], TranslationKey> = {
  agent: 'settings.memory.originAgent',
  manual: 'settings.memory.originManual',
  native: 'settings.memory.originNative',
};

/** The group before the scope is read: that it is loading, or that it failed. */
export function ScopeUnread({
  failed,
  pending,
  onRetry,
}: {
  failed: boolean;
  pending: boolean;
  onRetry: () => void;
}) {
  const { t } = useLocale();
  return (
    <SettingsGroup>
      {failed ? (
        <SettingsRow
          description={
            <ErrorText as="span" role="alert">
              {t('settings.memory.error')}
            </ErrorText>
          }
        >
          <button
            type="button"
            onClick={onRetry}
            disabled={pending}
            className={`ui-button ui-button-secondary ${ROW_BUTTON}`}
          >
            {t('settings.memory.retry')}
          </button>
        </SettingsRow>
      ) : (
        <SettingsRow description={<span role="status">{t('settings.memory.loading')}</span>} />
      )}
    </SettingsGroup>
  );
}

/** The group's last row: a field for a new memory, and Add. It keeps its draft until saved. */
export function AddMemoryForm({
  id,
  pending,
  onAdd,
}: {
  id: string;
  pending: boolean;
  onAdd: (content: string) => Promise<boolean>;
}) {
  const { t } = useLocale();
  const [draft, setDraft] = useState('');
  const field = useRef<HTMLInputElement>(null);
  return (
    <form
      className="flex min-h-[3.25rem] items-center gap-3 bg-surface px-4 py-2.5"
      onSubmit={async (event) => {
        event.preventDefault();
        const content = draft.trim();
        if (!content || pending) return;
        const form = event.currentTarget;
        if (await onAdd(content)) setDraft('');
        // Add is disabled while the memory is sent, and a browser takes focus
        // from it: give focus back to the field, for the next memory or to
        // correct a refused one, unless the owner has moved on meanwhile.
        const active = document.activeElement;
        if (!active || active === document.body || form.contains(active)) {
          field.current?.focus();
        }
      }}
    >
      <label htmlFor={id} className="sr-only">
        {t('settings.memory.addLabel')}
      </label>
      {/* Read-only, not disabled, while a memory is sent: a disabled field
          loses focus, and what the owner types next with it. */}
      <input
        ref={field}
        id={id}
        value={draft}
        maxLength={CONTENT_LIMIT}
        onChange={(event) => setDraft(event.target.value)}
        placeholder={t('settings.memory.addPlaceholder')}
        readOnly={pending}
        className={`ui-focus-ring -mx-1.5 min-w-0 flex-1 rounded-md bg-transparent px-1.5 text-sm leading-5 text-foreground placeholder:text-muted ${ROW_BUTTON}`}
      />
      <button
        type="submit"
        disabled={pending || !draft.trim()}
        className={`ui-button ui-button-secondary ${ROW_BUTTON}`}
      >
        {t('settings.memory.add')}
      </button>
    </form>
  );
}

/** Asks before every memory of the scope is cleared, under the group. */
export function ClearConfirm({
  title,
  pending,
  onConfirm,
  onCancel,
}: {
  title: string;
  pending: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const { t } = useLocale();
  return (
    <div role="group" aria-label={title} className="mt-3 px-4">
      <p className="text-sm font-medium leading-5 text-foreground">{title}</p>
      <p className="mt-0.5 max-w-lg text-pretty text-[13px] leading-5 text-secondary">
        {t('settings.memory.confirmDescription')}
      </p>
      <div className="mt-2.5 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={onConfirm}
          aria-disabled={pending}
          className={`ui-button ui-button-secondary ${ROW_BUTTON} text-status-error ${BUSY}`}
        >
          {t('settings.memory.confirmClear')}
        </button>
        <button
          type="button"
          onClick={onCancel}
          aria-disabled={pending}
          className={`ui-button ui-button-ghost ${ROW_BUTTON} ${BUSY}`}
        >
          {t('settings.memory.cancel')}
        </button>
      </div>
    </div>
  );
}

/** One saved memory: its text, who wrote it, and its editor or the question before deleting. */
export function MemoryRow({
  memory,
  pending,
  editing,
  removing,
  formatDate,
  onEdit,
  onSave,
  onRemove,
  onConfirmRemove,
}: {
  memory: AgentMemory;
  pending: boolean;
  editing: string | null;
  removing: boolean;
  formatDate: (value: string) => string;
  onEdit: (text: string | null) => void;
  onSave: () => void;
  onRemove: (confirming: boolean) => void;
  onConfirmRemove: () => void;
}) {
  const { t } = useLocale();
  const editorId = useId();

  const details =
    editing !== null ? (
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onSave();
        }}
      >
        <label htmlFor={editorId} className="text-[13px] font-medium leading-5 text-secondary">
          {t('settings.memory.editLabel')}
        </label>
        <textarea
          id={editorId}
          value={editing}
          maxLength={CONTENT_LIMIT}
          rows={2}
          autoFocus
          onChange={(event) => onEdit(event.target.value)}
          disabled={pending}
          className="ui-input mt-1 block w-full rounded-lg"
        />
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <button
            type="submit"
            disabled={!editing.trim()}
            aria-disabled={pending}
            className={`ui-button ui-button-secondary ${ROW_BUTTON} ${BUSY}`}
          >
            {t('settings.memory.save')}
          </button>
          <button
            type="button"
            onClick={() => onEdit(null)}
            aria-disabled={pending}
            className={`ui-button ui-button-ghost ${ROW_BUTTON} ${BUSY}`}
          >
            {t('settings.memory.cancel')}
          </button>
          <span className="ml-auto text-[13px] tabular-nums text-muted">
            {t('settings.memory.limit', { count: editing.length })}
          </span>
        </div>
      </form>
    ) : removing ? (
      <div className="flex flex-wrap items-center gap-2">
        <span className="mr-1 text-[13px] leading-5 text-secondary">
          {t('settings.memory.removeTitle')}
        </span>
        <button
          type="button"
          onClick={onConfirmRemove}
          aria-disabled={pending}
          className={`ui-button ui-button-secondary ${ROW_BUTTON} text-status-error ${BUSY}`}
        >
          {t('settings.memory.confirmRemove')}
        </button>
        <button
          type="button"
          onClick={() => onRemove(false)}
          aria-disabled={pending}
          className={`ui-button ui-button-ghost ${ROW_BUTTON} ${BUSY}`}
        >
          {t('settings.memory.cancel')}
        </button>
      </div>
    ) : null;

  return (
    <SettingsRow
      as="li"
      plain
      title={<span className="whitespace-pre-wrap">{memory.content}</span>}
      description={
        <>
          {t(ORIGIN_LABEL[memory.origin])}
          {memory.last_used_at
            ? ` · ${t('settings.memory.lastUsed', { date: formatDate(memory.last_used_at) })}`
            : ''}
        </>
      }
      details={details}
    >
      {editing === null ? (
        <>
          <button
            type="button"
            data-focus={`edit:${memory.id}`}
            onClick={() => onEdit(memory.content)}
            aria-disabled={pending}
            aria-label={t('settings.memory.edit')}
            title={t('settings.memory.edit')}
            className={`ui-icon-button ui-button-ghost ${ROW_ICON_BUTTON} ${BUSY}`}
          >
            <PencilIcon />
          </button>
          <button
            type="button"
            data-focus={`remove:${memory.id}`}
            onClick={() => onRemove(!removing)}
            aria-disabled={pending}
            aria-expanded={removing}
            aria-label={t('settings.memory.remove')}
            title={t('settings.memory.remove')}
            className={`ui-icon-button ui-button-ghost ${ROW_ICON_BUTTON} ${BUSY}`}
          >
            <TrashIcon />
          </button>
        </>
      ) : null}
    </SettingsRow>
  );
}
