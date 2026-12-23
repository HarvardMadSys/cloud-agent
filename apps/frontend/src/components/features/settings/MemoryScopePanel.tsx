'use client';

import { Switch } from '@/components/ui/Switch';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { Disclosing, DisclosingSlot } from '@/components/ui/Disclosing';
import { MovingRows } from '@/components/ui/MovingRows';
import { ErrorText } from '@/components/ui/ErrorText';
import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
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
import { APIError } from '@/lib/utils/errors';
import { SettingsGroup, SettingsRow, SettingsSection } from './layout';
import { memoryScope } from './settingsReads';
import { AddMemoryForm, BUSY, ClearConfirm, MemoryRow, ScopeUnread } from './MemoryScopeParts';

const PROBLEMS = {
  error: 'settings.memory.error',
  conflict: 'settings.memory.conflict',
  invalid: 'settings.memory.invalid',
  length: 'settings.memory.invalidLength',
  credential: 'settings.memory.invalidCredential',
  temporary: 'settings.memory.invalidTemporary',
  full: 'settings.memory.full',
  exists: 'settings.memory.exists',
} as const;
type Problem = keyof typeof PROBLEMS;

function problemOf(cause: unknown): Problem {
  if (cause instanceof APIError) {
    if (cause.code === 'memory_scope_full') return 'full';
    if (cause.code === 'memory_exists') return 'exists';
    if (cause.statusCode === 409) return 'conflict';
    const reason = cause.details?.reason;
    if (reason === 'length' || reason === 'credential' || reason === 'temporary') return reason;
    if (cause.statusCode === 400 || cause.statusCode === 422) return 'invalid';
  }
  return 'error';
}

type Change = (signal: AbortSignal) => Promise<unknown>;

/**
 * The memories of every project when `repo` is null, otherwise of that repository. `headerSlot` is
 * for a parent that draws the first section itself: the element Clear goes in.
 */
export function MemoryScopePanel({
  account,
  repo,
  title,
  headerSlot,
}: {
  /** Whose they are; the last ones read are kept under it. */
  account?: string;
  repo: string | null;
  title?: React.ReactNode;
  headerSlot?: HTMLElement | null;
}) {
  const { t, locale } = useLocale();
  const [scope, setScope] = useState(() => memoryScope.last(account, repo));
  const [pending, setPending] = useState(false);
  const [problem, setProblem] = useState<Problem | null>(null);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);
  const [confirmClear, setConfirmClear] = useState(false);
  const mounted = useRef(false);
  const request = useRef<AbortController | null>(null);
  /** Whether a change has been sent and what it left is not known yet. */
  const changing = useRef(false);
  const addId = useId();

  /**
   * Run one change, then show the scope as stored; a failure keeps drafts. `behind` the last
   * answer, a read holds nothing up, and the next change ends it.
   */
  const run = useCallback(
    async (change?: Change, returnsScope = false, behind = false): Promise<boolean> => {
      request.current?.abort();
      const controller = new AbortController();
      request.current = controller;
      setPending(!behind);
      setProblem(null);
      let succeeded = true;
      let result: unknown;
      changing.current = change !== undefined;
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
            : await (change ? memoryScope.reread : memoryScope.read)(account, repo);
        if (controller.signal.aborted || !mounted.current) return false;
        changing.current = false;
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
    [account, repo],
  );

  useEffect(() => {
    mounted.current = true;
    void run(undefined, false, memoryScope.last(account, repo) !== null);
    return () => {
      mounted.current = false;
      request.current?.abort();
      // The server may have made the change all the same.
      if (changing.current) memoryScope.forget(account, repo);
      changing.current = false;
    };
  }, [run, account, repo]);

  // The `data-focus` of the control to focus once the one pressed has gone ('add': the new-memory
  // field; 'clear': the Clear button, which may be outside the panel). Focus moved elsewhere
  // meanwhile stays.
  const panel = useRef<HTMLDivElement>(null);
  const clearButton = useRef<HTMLButtonElement>(null);
  const [refocus, setRefocus] = useState<string | null>(null);
  useEffect(() => {
    if (refocus === null) return;
    setRefocus(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    if (refocus === 'add') {
      document.getElementById(addId)?.focus();
      return;
    }
    if (refocus === 'clear') {
      clearButton.current?.focus();
      return;
    }
    const controls = panel.current?.querySelectorAll<HTMLElement>('[data-focus]') ?? [];
    [...controls].find((control) => control.dataset.focus === refocus)?.focus();
  }, [addId, refocus]);

  /** One change made from a row; once it is stored, focus goes to `target`. */
  const change = async (send: Change, target: string) => {
    if (pending) return;
    if (await run(send)) setRefocus(target);
  };

  const loadArchives = async () => {
    if (!scope?.archived_next_cursor || pending) return;
    const previous = scope.archived;
    const added: { first?: string } = {};
    const loaded = await run(async (signal) => {
      const page = await getMemories(repo, signal, scope.archived_next_cursor!);
      added.first = page.archived[0]?.id;
      return { ...page, archived: [...previous, ...page.archived] };
    }, true);
    // Show more stays while there are more and keeps focus, so this moves nothing.
    if (loaded && added.first) setRefocus(`restore:${added.first}`);
  };

  const formatDate = (value: string) =>
    new Date(value).toLocaleString(locale, { dateStyle: 'medium', timeStyle: 'short' });

  if (!scope) {
    return (
      <FirstSection title={title} headerSlot={headerSlot}>
        <ScopeUnread failed={problem !== null} pending={pending} onRetry={() => void run()} />
      </FirstSection>
    );
  }

  const clearTitle = repo
    ? t('settings.projectMemory.confirmTitle', { repo })
    : t('settings.memory.confirmTitle');
  // Clear deletes archived and waiting memories too. Its question, once open, can always be closed.
  const nothingToClear =
    !confirmClear && !scope.memories.length && !scope.archived.length && !scope.pending?.length;
  // Two of the sections come and go with what is in them.
  const sections = [
    ...(scope.pending?.length ? ['pending'] : []),
    'memories',
    ...(scope.archived.length ? ['archived'] : []),
  ];
  const closeClear = () => {
    setConfirmClear(false);
    setRefocus('clear');
  };

  return (
    <div ref={panel} aria-busy={pending}>
      <MovingRows rows={sections}>
        <FirstSection
          title={title}
          headerSlot={headerSlot}
          action={
            <button
              ref={clearButton}
              type="button"
              aria-expanded={confirmClear}
              onClick={() => {
                if (!pending && !nothingToClear) setConfirmClear((current) => !current);
              }}
              // Marked, not disabled: focus comes back here once the scope is cleared.
              aria-disabled={pending || nothingToClear}
              className={`ui-button ui-button-ghost ui-ghost-end aria-expanded:bg-surface-hover aria-expanded:text-foreground ${BUSY}`}
            >
              {t('settings.memory.clear')}
            </button>
          }
        >
          <SettingsGroup>
            <ScopeSwitches
              scope={scope}
              repo={repo}
              pending={pending}
              onChange={(send) =>
                void run(async (signal) => {
                  const next = (await send(signal)) as AgentMemoryScope;
                  memoryScope.keep(account, next, repo);
                  return next;
                }, true)
              }
            />
            <AddMemoryForm
              id={addId}
              pending={pending}
              onAdd={(content) => run((signal) => addMemory(repo, content, signal))}
            />
          </SettingsGroup>
          <DisclosingSlot>
            {confirmClear ? (
              <ClearConfirm
                title={clearTitle}
                pending={pending}
                onConfirm={async () => {
                  if (pending || !(await run((signal) => clearMemories(repo, signal)))) return;
                  closeClear();
                }}
                onCancel={() => {
                  if (!pending) closeClear();
                }}
              />
            ) : null}
          </DisclosingSlot>
          {problem ? (
            <ErrorText role="alert" className="mt-3 px-4 text-[13px] leading-5">
              {t(PROBLEMS[problem])}
            </ErrorText>
          ) : null}
        </FirstSection>

        <PendingSection memories={scope.pending ?? []} pending={pending} change={change} />

        <SettingsSection
          title={
            <>
              {t('settings.memory.memories')}{' '}
              <span className="tabular-nums">
                {t('settings.memory.count', { count: scope.memories.length })}
              </span>
            </>
          }
        >
          <SettingsGroup as="ul" rows={scope.memories.map((memory) => memory.id)}>
            {scope.memories.length === 0 ? (
              <SettingsRow as="li" description={t('settings.memory.empty')} />
            ) : null}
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
          </SettingsGroup>
        </SettingsSection>

        <ArchivedSection
          scope={scope}
          pending={pending}
          change={change}
          onMore={() => void loadArchives()}
        />
      </MovingRows>
    </div>
  );
}

/** The first section: the parent's, when it draws the header, else one of its own. */
function FirstSection({
  title,
  headerSlot,
  action,
  children,
}: {
  title?: React.ReactNode;
  headerSlot?: HTMLElement | null;
  action?: React.ReactNode;
  children: React.ReactNode;
}) {
  if (headerSlot === undefined) {
    return (
      <SettingsSection title={title} action={action}>
        {children}
      </SettingsSection>
    );
  }
  return (
    <>
      {headerSlot && action ? createPortal(action, headerSlot) : null}
      {children}
    </>
  );
}

function ScopeSwitches({
  scope,
  repo,
  pending,
  onChange,
}: {
  scope: AgentMemoryScope;
  repo: string | null;
  pending: boolean;
  onChange: (send: Change) => void;
}) {
  const { t } = useLocale();
  const enabledTitleId = useId();
  const pausedId = useId();
  const importTitleId = useId();
  const importHintId = useId();
  return (
    <>
      <SettingsRow
        title={t('settings.memory.enabled')}
        titleId={enabledTitleId}
        description={scope.enabled ? undefined : t('settings.memory.paused')}
        descriptionId={pausedId}
      >
        <Switch
          checked={scope.enabled}
          busy={pending}
          onChange={(enabled) => onChange((signal) => setMemoryEnabled(repo, enabled, signal))}
          aria-labelledby={enabledTitleId}
          aria-describedby={scope.enabled ? undefined : pausedId}
        />
      </SettingsRow>
      {/* Claude Code's own notes, each waiting for approval. */}
      {repo ? (
        <SettingsRow
          title={t('settings.memory.nativeImport')}
          titleId={importTitleId}
          description={t('settings.memory.nativeImportHint')}
          descriptionId={importHintId}
        >
          <Switch
            checked={scope.native_import ?? false}
            busy={pending}
            onChange={(enabled) => onChange((signal) => setNativeImport(repo, enabled, signal))}
            aria-labelledby={importTitleId}
            aria-describedby={importHintId}
          />
        </SettingsRow>
      ) : null}
    </>
  );
}

/** Notes offered for this scope, each to approve or discard. */
function PendingSection({
  memories,
  pending,
  change,
}: {
  memories: AgentMemory[];
  pending: boolean;
  change: (send: Change, target: string) => void;
}) {
  const { t } = useLocale();
  if (memories.length === 0) return null;
  return (
    <SettingsSection
      title={t('settings.memory.pendingTitle')}
      description={t('settings.memory.pendingHint')}
    >
      <SettingsGroup as="ul" rows={memories.map((memory) => memory.id)}>
        {memories.map((memory, index) => {
          // The next memory waiting, else the one before, else the field.
          const next = memories[index + 1] ?? memories[index - 1];
          const target = next ? `approve:${next.id}` : 'add';
          return (
            <SettingsRow
              key={memory.id}
              as="li"
              plain
              title={<span className="whitespace-pre-wrap">{memory.content}</span>}
            >
              <button
                type="button"
                onClick={() => change((signal) => deleteMemory(memory, signal), target)}
                aria-disabled={pending}
                className={`ui-button ui-button-ghost ${BUSY}`}
              >
                {t('settings.memory.discard')}
              </button>
              <button
                type="button"
                data-focus={`approve:${memory.id}`}
                onClick={() => change((signal) => approveMemory(memory, signal), target)}
                aria-disabled={pending}
                className={`ui-button ui-button-secondary ${BUSY}`}
              >
                {t('settings.memory.approve')}
              </button>
            </SettingsRow>
          );
        })}
      </SettingsGroup>
    </SettingsSection>
  );
}

/** One row that opens the archived memories under it, each with Restore. */
function ArchivedSection({
  scope,
  pending,
  change,
  onMore,
}: {
  scope: AgentMemoryScope;
  pending: boolean;
  change: (send: Change, target: string) => void;
  onMore: () => void;
}) {
  const { t } = useLocale();
  const [open, setOpen] = useState(false);
  const { archived } = scope;
  if (archived.length === 0) return null;
  const more = scope.archived_next_cursor ? '+' : '';
  const shown = open ? archived : [];
  return (
    <Disclosing open={open}>
      <SettingsSection>
        <SettingsGroup as="ul" rows={open ? archived.map((memory) => memory.id) : null}>
          <li className="bg-surface">
            <button
              type="button"
              aria-expanded={open}
              onClick={() => setOpen((current) => !current)}
              className="ui-focus-ring flex min-h-[3.25rem] w-full items-center justify-between gap-3 px-4 py-2.5 text-left text-sm font-medium leading-5 text-foreground -outline-offset-2 ui-press-wide hover:bg-surface-hover"
            >
              {t('settings.memory.archived', { count: `${archived.length}${more}` })}
              <DisclosureChevron open={open} className="text-muted" />
            </button>
            {open ? (
              <p
                data-disclosure-body=""
                className="max-w-lg text-pretty px-4 pb-3 pt-1 text-[13px] leading-5 text-secondary"
              >
                {t('settings.memory.archivedHint')}
              </p>
            ) : null}
          </li>
          {shown.map((memory, index) => {
            // The next archived memory to restore, else the one restored.
            const next = archived[index + 1] ?? archived[index - 1];
            const target = next ? `restore:${next.id}` : `edit:${memory.id}`;
            return (
              <SettingsRow
                key={memory.id}
                as="li"
                plain
                disclosed
                title={<span className="whitespace-pre-wrap text-secondary">{memory.content}</span>}
              >
                <button
                  type="button"
                  data-focus={`restore:${memory.id}`}
                  onClick={() => change((signal) => restoreMemory(memory, signal), target)}
                  aria-disabled={pending}
                  className={`ui-button ui-button-secondary ${BUSY}`}
                >
                  {t('settings.memory.restore')}
                </button>
              </SettingsRow>
            );
          })}
          {open && scope.archived_next_cursor ? (
            <li data-disclosure-body="" className="bg-surface">
              <button
                type="button"
                aria-disabled={pending}
                onClick={onMore}
                className={`ui-focus-ring flex min-h-11 w-full items-center px-4 text-left text-[13px] font-medium text-secondary -outline-offset-2 transition-colors hover:bg-surface-hover hover:text-foreground motion-reduce:transition-none ${BUSY}`}
              >
                {t('sidebar.loadMore')}
              </button>
            </li>
          ) : null}
        </SettingsGroup>
      </SettingsSection>
    </Disclosing>
  );
}
