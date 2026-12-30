'use client';

import { ConfirmInline } from '@/components/ui/ConfirmInline';
import { FormField } from '@/components/ui/FormField';
import { ErrorText } from '@/components/ui/ErrorText';
import { PencilIcon, TrashIcon } from '@/components/ui/icons';
import { useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import { Button } from '@/components/ui/Button';
import type { AgentMemory } from '@/lib/api/agentMemory';
import type { TranslationKey } from '@/lib/i18n/translate';
import { SettingsGroup, SettingsLoading, SettingsRow } from '@/components/ui/SettingsRows';
import { IconButton } from '@/components/ui/IconButton';

/** The longest memory the service accepts (`MEMORY_CONTENT_LIMIT`). */
const CONTENT_LIMIT = 240;

/**
 * The length of `text` as the service counts it: it collapses whitespace, drops control and format
 * characters, and counts an emoji as one. A field takes a text of any length: with a `maxLength`,
 * the browser would cut a pasted one without a word.
 */
function memoryLength(text: string): number {
  const stored = text
    .replace(/(?!\s)\p{C}/gu, '')
    .replace(/\s+/g, ' ')
    .trim();
  return [...stored].length;
}

function MemoryLength({ id, length }: { id?: string; length: number }) {
  const { t } = useLocale();
  return (
    <span
      id={id}
      className={`ml-auto text-[13px] tabular-nums ${length > CONTENT_LIMIT ? 'text-status-error' : 'text-muted'}`}
    >
      {t('settings.memory.limit', { count: length })}
    </span>
  );
}

const ORIGIN_LABEL: Record<AgentMemory['origin'], TranslationKey> = {
  agent: 'settings.memory.originAgent',
  manual: 'settings.memory.originManual',
  native: 'settings.memory.originNative',
};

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
  if (!failed) return <SettingsLoading>{t('settings.memory.loading')}</SettingsLoading>;
  return (
    <SettingsGroup>
      <SettingsRow
        description={
          <ErrorText as="span" role="alert">
            {t('settings.memory.error')}
          </ErrorText>
        }
      >
        <Button onClick={onRetry} disabled={pending}>
          {t('settings.memory.retry')}
        </Button>
      </SettingsRow>
    </SettingsGroup>
  );
}

/** Keeps its draft until saved. */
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
  const length = memoryLength(draft);
  const tooLong = length > CONTENT_LIMIT;
  return (
    <form
      className="flex min-h-[3.25rem] flex-wrap items-center gap-x-3 gap-y-1.5 bg-surface px-4 py-2.5"
      onSubmit={async (event) => {
        event.preventDefault();
        const content = draft.trim();
        if (!content || tooLong || pending) return;
        const form = event.currentTarget;
        if (await onAdd(content)) setDraft('');
        // Add is disabled once it has nothing to send, and the browser takes focus from it: give it
        // to the field, unless the owner has moved on.
        const active = document.activeElement;
        if (!active || active === document.body || form.contains(active)) {
          field.current?.focus();
        }
      }}
    >
      <label htmlFor={id} className="sr-only">
        {t('settings.memory.addLabel')}
      </label>
      {/* Read-only, not disabled: a disabled field loses focus and what is typed next. */}
      <input
        ref={field}
        id={id}
        data-focus="add"
        value={draft}
        aria-invalid={tooLong || undefined}
        aria-describedby={tooLong ? `${id}-error ${id}-length` : undefined}
        onChange={(event) => setDraft(event.target.value)}
        placeholder={t('settings.memory.addPlaceholder')}
        readOnly={pending}
        className="ui-focus-ring -mx-1.5 min-h-8 min-w-0 flex-1 rounded-md bg-transparent px-1.5 text-sm leading-5 text-foreground placeholder:text-muted [@media(pointer:coarse)]:min-h-11 max-md:[@media(pointer:coarse)]:text-base/5"
      />
      <Button type="submit" disabled={!draft.trim() || tooLong} held={pending}>
        {t('settings.memory.add')}
      </Button>
      {tooLong ? (
        <div className="flex w-full items-baseline gap-3">
          <ErrorText id={`${id}-error`} role="alert" className="text-xs leading-5">
            {t('settings.memory.invalidLength')}
          </ErrorText>
          <MemoryLength id={`${id}-length`} length={length} />
        </div>
      ) : null}
    </form>
  );
}

/** Asks before every memory of the scope is cleared. */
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
    <ConfirmInline
      className="mt-3 px-4"
      title={title}
      confirmLabel={t('settings.memory.confirmClear')}
      cancelLabel={t('settings.memory.cancel')}
      busy={pending}
      onConfirm={onConfirm}
      onCancel={onCancel}
    >
      <p className="max-w-lg">{t('settings.memory.confirmDescription')}</p>
    </ConfirmInline>
  );
}

/** One saved memory, with its editor or the question before deleting. */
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
  const length = memoryLength(editing ?? '');
  const tooLong = length > CONTENT_LIMIT;

  const details =
    editing !== null ? (
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!tooLong) onSave();
        }}
      >
        <FormField
          label={t('settings.memory.editLabel')}
          error={tooLong ? t('settings.memory.invalidLength') : undefined}
          announceError
        >
          <textarea
            data-focus={`edit:${memory.id}`}
            value={editing}
            aria-describedby={`${memory.id}-length`}
            rows={2}
            autoFocus
            onChange={(event) => onEdit(event.target.value)}
            disabled={pending}
            className="ui-input w-full"
          />
        </FormField>
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Button type="submit" disabled={!editing.trim() || tooLong} held={pending}>
            {t('settings.memory.save')}
          </Button>
          <Button look="ghost" onClick={() => onEdit(null)} held={pending}>
            {t('settings.memory.cancel')}
          </Button>
          <MemoryLength id={`${memory.id}-length`} length={length} />
        </div>
      </form>
    ) : removing ? (
      <ConfirmInline
        title={t('settings.memory.removeTitle')}
        confirmLabel={t('settings.memory.confirmRemove')}
        cancelLabel={t('settings.memory.cancel')}
        busy={pending}
        onConfirm={onConfirmRemove}
        onCancel={() => onRemove(false)}
      />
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
          <IconButton
            data-focus={`edit:${memory.id}`}
            onClick={() => onEdit(memory.content)}
            aria-disabled={pending}
            label={t('settings.memory.edit')}
            title={t('settings.memory.edit')}
          >
            <PencilIcon />
          </IconButton>
          <IconButton
            data-focus={`remove:${memory.id}`}
            onClick={() => onRemove(!removing)}
            aria-disabled={pending}
            aria-expanded={removing}
            label={t('settings.memory.remove')}
            title={t('settings.memory.remove')}
            className="ui-ghost-end"
          >
            <TrashIcon />
          </IconButton>
        </>
      ) : null}
    </SettingsRow>
  );
}
