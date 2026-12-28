'use client';

import { useEffect, useId, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { FormField } from '@/components/ui/FormField';
import { MENU_ACTIONS, MENU_POSITIONED, MENU_ROW, menuRowClass } from '@/components/ui/menuStyles';
import { usePopupMenu } from '@/components/ui/usePopupMenu';
import {
  listAllAgentThreadEvents,
  pinAgentJob,
  renameAgentJob,
  unpinAgentJob,
} from '@/lib/api/agents';
import { onAgentSessionsChanged } from '@/lib/api/agentSessionEvents';
import { failure, say, type TranslationKey } from '@/lib/i18n/translate';
import { useAction } from '@/lib/useAction';
import type { ForkKind } from '../fork/forkKinds';
import { ForkMenuItem } from '../fork/ForkMenuItem';
import { saveTaskLog } from '../trajectory/taskLog';
import type { AgentJob } from '../types';
import { ErrorText } from '@/components/ui/ErrorText';
import { DownloadIcon, MoreIcon } from '@/components/ui/icons';
import { IconButton } from '@/components/ui/IconButton';

const ACTION_FAILED = {
  rename: 'taskActions.renameFailed',
  pin: 'taskActions.pinFailed',
} as const;

export function ThreadActions({
  job,
  forkBlocked,
  making,
  onFork,
  onRename,
  onEnvironment,
}: {
  job: AgentJob;
  forkBlocked: TranslationKey | null;
  making: ForkKind | null;
  onFork: (kind: 'fork' | 'join') => void;
  onRename: (title: string) => void;
  onEnvironment?: () => void;
}) {
  const t = useT();
  const id = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const openRef = useRef(open);
  openRef.current = open;
  const [renaming, setRenaming] = useState(false);
  const [title, setTitle] = useState(job.title);
  const [pinned, setPinned] = useState(Boolean(job.pinnedAt));
  const [downloading, setDownloading] = useState(false);
  // A failed download is told by `fail`, without a key.
  const {
    busy: pending,
    error,
    run,
    fail,
    clear,
  } = useAction<'rename' | 'pin'>((cause, key) =>
    say(t, failure(cause, key === true ? 'taskActions.downloadLogFailed' : ACTION_FAILED[key])),
  );
  const busy = pending !== false;
  const download = useRef<AbortController | null>(null);

  // Opening another conversation remounts this menu: an unfinished read must not save a file the
  // reader has stopped waiting for.
  useEffect(() => () => download.current?.abort(), []);

  useEffect(() => setPinned(Boolean(job.pinnedAt)), [job.pinnedAt]);
  useEffect(
    () =>
      onAgentSessionsChanged((change) => {
        if (!change.threadIds.includes(job.threadId)) return;
        if (change.pinnedAt !== undefined) setPinned(Boolean(change.pinnedAt));
      }),
    [job.threadId, job.id],
  );

  function close() {
    setOpen(false);
    setRenaming(false);
    clear();
    trigger.current?.focus();
  }

  useEffect(() => {
    if (renaming) input.current?.select();
  }, [renaming]);

  const popup = usePopupMenu({
    open,
    onOpenChange: (nextOpen) => {
      if (nextOpen) clear();
      setOpen(nextOpen);
    },
    triggerRef: trigger,
    menuRef: menu,
    placement: { gap: 4, width: 216, maxWidth: 240, preferredHeight: 220, maxHeight: 400 },
  });

  async function saveTitle() {
    const result = await renameAgentJob(job.id, title.trim());
    onRename(result.title);
    close();
  }

  async function togglePin() {
    const result = await (pinned ? unpinAgentJob(job.id) : pinAgentJob(job.id));
    setPinned(result.pinned);
    close();
  }

  /**
   * Read from the server, not this page, so the file holds the whole thread whatever the page has
   * loaded.
   */
  async function downloadSessionLog() {
    if (download.current) return;
    const controller = new AbortController();
    download.current = controller;
    setDownloading(true);
    clear();
    try {
      const events = await listAllAgentThreadEvents(job.id, { signal: controller.signal });
      saveTaskLog(events, `task-log-${job.threadId}.ndjson`, t);
      // Dismissed while the log was read: focus stays where the owner moved it.
      if (openRef.current) close();
    } catch (cause) {
      if (controller.signal.aborted) return;
      if (openRef.current) fail(cause);
      else toast.error(say(t, failure(cause, 'taskActions.downloadLogFailed')));
    } finally {
      download.current = null;
      if (!controller.signal.aborted) setDownloading(false);
    }
  }

  const itemClass = (inactive: boolean) => (inactive ? menuRowClass({ disabled: true }) : MENU_ROW);
  return (
    <div className="relative shrink-0">
      <IconButton
        ref={trigger}
        label={t('taskActions.options')}
        tip={t('taskActions.options')}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => {
          clear();
          setOpen(!open);
        }}
        onKeyDown={popup.triggerKeyDown}
      >
        <MoreIcon size={20} />
      </IconButton>
      {open && (
        <div
          id={id}
          ref={menu}
          role="menu"
          aria-label={t('taskActions.options')}
          style={popup.style}
          className={`${MENU_ACTIONS} ${MENU_POSITIONED} w-48`}
          onKeyDown={popup.onKeyDown}
        >
          <button
            role="menuitem"
            tabIndex={-1}
            disabled={busy}
            className={itemClass(busy)}
            onClick={() => {
              setTitle(job.title);
              clear();
              setOpen(false);
              setRenaming(true);
            }}
          >
            {t('taskActions.rename')}
          </button>
          {onEnvironment && (
            <button
              type="button"
              role="menuitem"
              tabIndex={-1}
              className={itemClass(false)}
              onClick={() => {
                setOpen(false);
                onEnvironment();
              }}
            >
              {t('environment.configure')}
            </button>
          )}
          <button
            role="menuitem"
            tabIndex={-1}
            aria-disabled={busy}
            className={itemClass(busy)}
            onClick={() => void run(togglePin, 'pin')}
          >
            {t(pinned ? 'taskActions.unpin' : 'taskActions.pin')}
          </button>
          {(['fork', 'join'] as const).map((kind) => (
            <ForkMenuItem
              key={kind}
              kind={kind}
              blocked={forkBlocked}
              making={making}
              busy={busy}
              onSelect={() => {
                close();
                onFork(kind);
              }}
            />
          ))}
          <button
            role="menuitem"
            tabIndex={-1}
            aria-disabled={downloading}
            aria-busy={downloading}
            className={itemClass(downloading)}
            onClick={() => void downloadSessionLog()}
          >
            {t(downloading ? 'taskActions.downloadingLog' : 'taskActions.downloadLog')}
            <DownloadIcon size={14} className="ml-auto text-muted" />
          </button>
          {error && (
            <ErrorText role="alert" className="px-3 py-2 text-xs">
              {error}
            </ErrorText>
          )}
        </div>
      )}
      {renaming && (
        <DialogFrame
          size="md"
          title={t('taskActions.renameTitle')}
          closeLabel={t('taskActions.close')}
          onClose={close}
          busy={busy}
          initialFocus="input"
          returnFocus={trigger}
          onSubmit={(event) => {
            event.preventDefault();
            if (title.trim()) void run(saveTitle, 'rename');
          }}
          footer={
            <>
              <button
                type="button"
                disabled={busy}
                onClick={close}
                className="ui-button ui-button-ghost"
              >
                {t('taskActions.cancel')}
              </button>
              <button
                type="submit"
                disabled={!title.trim()}
                aria-disabled={busy}
                aria-busy={busy}
                className="ui-button ui-button-primary ui-button-held"
              >
                {t(busy ? 'taskActions.saving' : 'taskActions.save')}
              </button>
            </>
          }
        >
          <FormField label={t('taskActions.title')}>
            <input
              ref={input}
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              maxLength={160}
              required
              readOnly={busy}
              className="ui-input w-full"
            />
          </FormField>
          {error && (
            <ErrorText role="alert" className="mt-3 text-sm">
              {error}
            </ErrorText>
          )}
        </DialogFrame>
      )}
    </div>
  );
}
