'use client';

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { useLocale } from '@/components/providers';
import {
  addMemory,
  approveMemory,
  clearMemories,
  deleteMemory,
  getMemories,
  restoreMemory,
  setMemoryEnabled,
  setNativeImport,
  updateMemory,
  type AgentMemory,
  type AgentMemoryScope,
} from '@/lib/api/agentMemory';
import type { TranslationKey } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { ChevronIcon, PencilIcon, TrashIcon } from './icons';
import { ErrorText } from '@/components/ui/ErrorText';

const CONTENT_LIMIT = 240;

// A control is marked aria-disabled while a change is sent, not disabled: a
// browser takes focus from a disabled control, and that is often the one just
// pressed. A press then does nothing. It looks as a disabled one would.
const BUSY = 'aria-disabled:cursor-not-allowed aria-disabled:opacity-50';

/** Who wrote a memory, as the owner reads it under the memory. */
const ORIGIN_LABEL: Record<AgentMemory['origin'], TranslationKey> = {
  agent: 'settings.memory.originAgent',
  manual: 'settings.memory.originManual',
  native: 'settings.memory.originNative',
};

const PROBLEMS = {
  error: 'settings.memory.error',
  conflict: 'settings.memory.conflict',
  invalid: 'settings.memory.invalid',
  full: 'settings.memory.full',
} as const;
type Problem = keyof typeof PROBLEMS;

/** What went wrong, by the reason the API names, in words the owner can act on. */
function problemOf(cause: unknown): Problem {
  if (cause instanceof APIError) {
    if (cause.code === 'memory_scope_full') return 'full';
    if (cause.statusCode === 409) return 'conflict';
    if (cause.statusCode === 400 || cause.statusCode === 422) return 'invalid';
  }
  return 'error';
}

/** The memories of every project when `repo` is null, otherwise of that repository. */
export function MemoryScopePanel({ repo }: { repo: string | null }) {
  const { t, locale } = useLocale();
  const [scope, setScope] = useState<AgentMemoryScope | null>(null);
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [draft, setDraft] = useState('');
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const mounted = useRef(false);
  const request = useRef<AbortController | null>(null);
  const addField = useRef<HTMLInputElement>(null);
  const addId = useId();
  const importHintId = useId();
  const pendingTitleId = useId();

  /** Run one change, then show the scope as stored; a failure keeps drafts. */
  const run = useCallback(
    async (
      change?: (signal: AbortSignal) => Promise<unknown>,
      returnsScope = false,
    ): Promise<boolean> => {
      request.current?.abort();
      const controller = new AbortController();
      request.current = controller;
      setPending(true);
      setProblem(null);
      let succeeded = true;
      let result: unknown;
      try {
        if (change) result = await change(controller.signal);
      } catch (cause) {
        if (controller.signal.aborted || !mounted.current) return false;
        setProblem(problemOf(cause));
        succeeded = false;
      }
      try {
        const next =
          returnsScope && succeeded
            ? (result as AgentMemoryScope)
            : await getMemories(repo, controller.signal);
        if (controller.signal.aborted || !mounted.current) return false;
        setScope(next);
      } catch {
        if (controller.signal.aborted || !mounted.current) return false;
        setProblem((current) => current ?? 'error');
        succeeded = false;
      } finally {
        if (mounted.current && !controller.signal.aborted) setPending(false);
      }
      return succeeded;
    },
    [repo],
  );

  useEffect(() => {
    mounted.current = true;
    void run();
    return () => {
      mounted.current = false;
      request.current?.abort();
    };
  }, [run]);

  // The control to give focus to once the one just pressed has gone with the
  // change it made: a confirmation or an editor that closed, a memory deleted
  // or restored, the last archive page loaded. Its `data-focus` names it, and
  // 'add' the field for a new memory. Focus moved elsewhere meanwhile stays.
  const panel = useRef<HTMLDivElement>(null);
  const [refocus, setRefocus] = useState<string | null>(null);
  useEffect(() => {
    if (refocus === null) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const controls = panel.current?.querySelectorAll<HTMLElement>('[data-focus]') ?? [];
    const target =
      refocus === 'add'
        ? document.getElementById(addId)
        : [...controls].find((control) => control.dataset.focus === refocus);
    target?.focus();
  }, [addId, refocus]);

  const loadArchives = async () => {
    if (!scope?.archived_next_cursor || pending) return;
    const previous = scope.archived;
    const added: { first?: string } = {};
    const loaded = await run(async (signal) => {
      const page = await getMemories(repo, signal, scope.archived_next_cursor!);
      added.first = page.archived[0]?.id;
      return { ...page, archived: [...previous, ...page.archived] };
    }, true);
    // Show more stays while there are more: it keeps focus, and this moves nothing.
    if (loaded && added.first) setRefocus(`restore:${added.first}`);
  };

  const formatDate = (value: string) =>
    new Date(value).toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' });

  if (!scope) {
    return problem ? (
      <div role="alert" className="mt-4 flex flex-wrap items-center gap-3 text-sm">
        <ErrorText as="span">{t('settings.memory.error')}</ErrorText>
        <button
          type="button"
          onClick={() => void run()}
          disabled={pending}
          className="ui-button ui-button-secondary min-h-11"
        >
          {t('settings.memory.retry')}
        </button>
      </div>
    ) : (
      <p role="status" className="mt-4 text-sm text-muted">
        {t('settings.memory.loading')}
      </p>
    );
  }

  const clearTitle = repo
    ? t('settings.projectMemory.confirmTitle', { repo })
    : t('settings.memory.confirmTitle');

  return (
    <div ref={panel} aria-busy={pending}>
      <div className="mt-4 flex flex-wrap items-center gap-x-4 gap-y-1">
        <label className="flex min-h-11 items-center gap-3 text-sm font-medium text-foreground">
          <input
            type="checkbox"
            role="switch"
            checked={scope.enabled}
            onChange={(event) => {
              if (pending) return;
              const enabled = event.target.checked;
              void run((signal) => setMemoryEnabled(repo, enabled, signal), true);
            }}
            aria-disabled={pending}
            className={`h-4 w-4 accent-crimson ${BUSY}`}
          />
          {t('settings.memory.enabled')}
        </label>
        <button
          type="button"
          data-focus="clear"
          aria-expanded={confirmClear}
          onClick={() => {
            if (!pending) setConfirmClear((current) => !current);
          }}
          aria-disabled={pending}
          className={`ui-button ui-button-ghost min-h-11 aria-expanded:bg-surface-hover aria-expanded:text-foreground sm:ml-auto ${BUSY}`}
        >
          {t('settings.memory.clear')}
        </button>
      </div>
      {!scope.enabled ? (
        <p className="mt-1 text-xs leading-relaxed text-secondary">{t('settings.memory.paused')}</p>
      ) : null}

      {/* A repository's own switch: Claude Code's notes in its sandboxes are
          offered here, each waiting for approval, unless its owner turns this off. */}
      {repo ? (
        <>
          <label className="mt-1 flex min-h-11 items-center gap-3 text-sm font-medium text-foreground">
            <input
              type="checkbox"
              role="switch"
              checked={scope.native_import ?? false}
              onChange={(event) => {
                if (pending) return;
                const enabled = event.target.checked;
                void run((signal) => setNativeImport(repo, enabled, signal), true);
              }}
              aria-disabled={pending}
              aria-describedby={importHintId}
              className={`h-4 w-4 accent-crimson ${BUSY}`}
            />
            {t('settings.memory.nativeImport')}
          </label>
          <p id={importHintId} className="text-xs leading-relaxed text-secondary">
            {t('settings.memory.nativeImportHint')}
          </p>
        </>
      ) : null}

      {confirmClear ? (
        <div
          role="group"
          aria-label={clearTitle}
          className="mt-2 rounded-lg border border-border bg-surface-muted p-3"
        >
          <p className="text-sm font-medium text-foreground">{clearTitle}</p>
          <p className="mt-1 text-xs leading-relaxed text-secondary">
            {t('settings.memory.confirmDescription')}
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={async () => {
                if (pending || !(await run((signal) => clearMemories(repo, signal)))) return;
                setConfirmClear(false);
                setRefocus('clear');
              }}
              aria-disabled={pending}
              className={`ui-button ui-button-secondary min-h-11 text-status-error ${BUSY}`}
            >
              {t('settings.memory.confirmClear')}
            </button>
            <button
              type="button"
              onClick={() => {
                if (pending) return;
                setConfirmClear(false);
                setRefocus('clear');
              }}
              aria-disabled={pending}
              className={`ui-button ui-button-ghost min-h-11 ${BUSY}`}
            >
              {t('settings.memory.cancel')}
            </button>
          </div>
        </div>
      ) : null}

      {problem ? (
        <ErrorText role="alert" className="mt-3 text-sm">
          {t(PROBLEMS[problem])}
        </ErrorText>
      ) : null}

      <form
        className="mt-4 flex flex-col gap-2 sm:flex-row sm:items-start"
        onSubmit={async (event) => {
          event.preventDefault();
          const content = draft.trim();
          if (!content || pending) return;
          const form = event.currentTarget;
          if (await run((signal) => addMemory(repo, content, signal))) setDraft('');
          // Add is disabled while the memory is sent, and a browser takes focus
          // from it: give focus back to the field, for the next memory or to
          // correct a refused one, unless the owner has moved on meanwhile.
          const active = document.activeElement;
          if (!active || active === document.body || form.contains(active)) {
            addField.current?.focus();
          }
        }}
      >
        <label htmlFor={addId} className="sr-only">
          {t('settings.memory.addLabel')}
        </label>
        {/* Read-only, not disabled, while a memory is sent: a disabled field
            loses focus, and what the owner types next with it. */}
        <input
          ref={addField}
          id={addId}
          value={draft}
          maxLength={CONTENT_LIMIT}
          onChange={(event) => setDraft(event.target.value)}
          placeholder={t('settings.memory.addPlaceholder')}
          readOnly={pending}
          className="ui-input min-h-11 min-w-0 flex-1 rounded-lg"
        />
        <button
          type="submit"
          disabled={pending || !draft.trim()}
          className="ui-button ui-button-primary min-h-11"
        >
          {t('settings.memory.add')}
        </button>
      </form>

      {scope.pending?.length ? (
        <section aria-labelledby={pendingTitleId} className="mt-4">
          <h2 id={pendingTitleId} className="text-sm font-semibold text-foreground">
            {t('settings.memory.pendingTitle')}
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-secondary">
            {t('settings.memory.pendingHint')}
          </p>
          <ul className="mt-2 max-h-96 divide-y divide-border overflow-y-auto rounded-lg border border-border">
            {scope.pending.map((memory, index) => {
              // The next memory waiting, else the one before, else the field.
              const neighbour = () => {
                const list = scope.pending ?? [];
                const next = list[index + 1] ?? list[index - 1];
                return next ? `approve:${next.id}` : 'add';
              };
              return (
                <li key={memory.id} className="flex flex-wrap items-start gap-2 p-3">
                  <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm text-foreground">
                    {memory.content}
                  </p>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      data-focus={`approve:${memory.id}`}
                      onClick={async () => {
                        if (pending) return;
                        const target = neighbour();
                        if (!(await run((signal) => approveMemory(memory, signal)))) return;
                        setRefocus(target);
                      }}
                      aria-disabled={pending}
                      className={`ui-button ui-button-secondary min-h-11 ${BUSY}`}
                    >
                      {t('settings.memory.approve')}
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        if (pending) return;
                        const target = neighbour();
                        if (!(await run((signal) => deleteMemory(memory, signal)))) return;
                        setRefocus(target);
                      }}
                      aria-disabled={pending}
                      className={`ui-button ui-button-ghost min-h-11 ${BUSY}`}
                    >
                      {t('settings.memory.discard')}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      ) : null}

      <div className="mt-4 flex items-baseline justify-between gap-3">
        <h2 className="text-sm font-semibold text-foreground">{t('settings.memory.memories')}</h2>
        <span className="text-xs text-muted">
          {t('settings.memory.count', { count: scope.memories.length })}
        </span>
      </div>
      {scope.memories.length ? (
        <ul className="mt-2 max-h-96 divide-y divide-border overflow-y-auto rounded-lg border border-border">
          {scope.memories.map((memory, index) => (
            <MemoryRow
              key={memory.id}
              memory={memory}
              pending={pending}
              editing={editing?.id === memory.id ? editing.text : null}
              removing={removing === memory.id}
              formatDate={formatDate}
              onEdit={(text) => {
                if (pending) return;
                setEditing(text === null ? null : { id: memory.id, text });
                if (text === null) setRefocus(`edit:${memory.id}`);
              }}
              onSave={async () => {
                if (!editing || pending) return;
                const text = editing.text.trim();
                if (!(await run((signal) => updateMemory(memory, text, memory.repo, signal))))
                  return;
                setEditing(null);
                setRefocus(`edit:${memory.id}`);
              }}
              onRemove={(confirming) => {
                if (pending) return;
                setRemoving(confirming ? memory.id : null);
                if (!confirming) setRefocus(`remove:${memory.id}`);
              }}
              onConfirmRemove={async () => {
                if (pending) return;
                // The memory that takes its place, else the one before, else the field.
                const next = scope.memories[index + 1] ?? scope.memories[index - 1];
                if (!(await run((signal) => deleteMemory(memory, signal)))) return;
                setRemoving(null);
                setRefocus(next ? `edit:${next.id}` : 'add');
              }}
            />
          ))}
        </ul>
      ) : (
        <p className="mt-2 text-sm leading-relaxed text-secondary">{t('settings.memory.empty')}</p>
      )}

      {scope.archived.length ? (
        <details className="group mt-4 rounded-lg border border-border">
          <summary className="ui-focus-ring flex min-h-11 cursor-pointer list-none items-center gap-2 rounded-lg px-3 text-sm font-medium text-foreground hover:bg-surface-hover [&::-webkit-details-marker]:hidden">
            <ChevronIcon className="h-4 w-4 shrink-0 text-muted transition-transform group-open:rotate-90" />
            {t('settings.memory.archived', {
              count: `${scope.archived.length}${scope.archived_next_cursor ? '+' : ''}`,
            })}
          </summary>
          <div className="border-t border-border p-3">
            <p className="text-xs leading-relaxed text-secondary">
              {t('settings.memory.archivedHint')}
            </p>
            <ul className="mt-2 space-y-2">
              {scope.archived.map((memory, index) => (
                <li key={memory.id} className="flex items-start gap-3">
                  <p className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm text-secondary">
                    {memory.content}
                  </p>
                  <button
                    type="button"
                    data-focus={`restore:${memory.id}`}
                    onClick={async () => {
                      if (pending) return;
                      // The next archived memory to restore, else the one restored.
                      const next = scope.archived[index + 1] ?? scope.archived[index - 1];
                      if (!(await run((signal) => restoreMemory(memory, signal)))) return;
                      setRefocus(next ? `restore:${next.id}` : `edit:${memory.id}`);
                    }}
                    aria-disabled={pending}
                    className={`ui-button ui-button-secondary min-h-11 ${BUSY}`}
                  >
                    {t('settings.memory.restore')}
                  </button>
                </li>
              ))}
            </ul>
            {scope.archived_next_cursor ? (
              <button
                type="button"
                aria-disabled={pending}
                onClick={() => void loadArchives()}
                className={`ui-button ui-button-secondary mt-2 min-h-11 ${BUSY}`}
              >
                {t('sidebar.loadMore')}
              </button>
            ) : null}
          </div>
        </details>
      ) : null}
    </div>
  );
}

function MemoryRow({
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

  return (
    <li className="p-3">
      {editing !== null ? (
        <form
          onSubmit={(event) => {
            event.preventDefault();
            onSave();
          }}
        >
          <label htmlFor={editorId} className="text-xs font-medium text-foreground">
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
              className={`ui-button ui-button-primary min-h-11 ${BUSY}`}
            >
              {t('settings.memory.save')}
            </button>
            <button
              type="button"
              onClick={() => onEdit(null)}
              aria-disabled={pending}
              className={`ui-button ui-button-ghost min-h-11 ${BUSY}`}
            >
              {t('settings.memory.cancel')}
            </button>
            <span className="ml-auto text-xs text-muted">
              {t('settings.memory.limit', { count: editing.length })}
            </span>
          </div>
        </form>
      ) : (
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <p className="whitespace-pre-wrap break-words text-sm text-foreground">
              {memory.content}
            </p>
            <p className="mt-1 text-xs text-secondary">
              {t(ORIGIN_LABEL[memory.origin])}
              {memory.last_used_at
                ? ` · ${t('settings.memory.lastUsed', { date: formatDate(memory.last_used_at) })}`
                : ''}
            </p>
          </div>
          <button
            type="button"
            data-focus={`edit:${memory.id}`}
            onClick={() => onEdit(memory.content)}
            aria-disabled={pending}
            aria-label={t('settings.memory.edit')}
            title={t('settings.memory.edit')}
            className={`ui-icon-button ui-button-ghost min-h-11 min-w-11 ${BUSY}`}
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
            className={`ui-icon-button ui-button-ghost min-h-11 min-w-11 ${BUSY}`}
          >
            <TrashIcon />
          </button>
        </div>
      )}
      {removing && editing === null ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <span className="text-xs text-secondary">{t('settings.memory.removeTitle')}</span>
          <button
            type="button"
            onClick={onConfirmRemove}
            aria-disabled={pending}
            className={`ui-button ui-button-secondary min-h-11 text-status-error ${BUSY}`}
          >
            {t('settings.memory.confirmRemove')}
          </button>
          <button
            type="button"
            onClick={() => onRemove(false)}
            aria-disabled={pending}
            className={`ui-button ui-button-ghost min-h-11 ${BUSY}`}
          >
            {t('settings.memory.cancel')}
          </button>
        </div>
      ) : null}
    </li>
  );
}
