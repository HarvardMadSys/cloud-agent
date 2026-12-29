'use client';

import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { useCallback, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { usePhone } from '@/lib/phoneScreen';
import toast from 'react-hot-toast';

import { useT } from '@/components/providers/LocaleProvider';
import { Button } from '@/components/ui/Button';
import { formatFileSize } from '@/lib/metricFormat';
import { isComposingText } from '@/lib/keyboardShortcuts';
import type { PendingMessageApi } from '@/lib/api/pendingMessages';

import { useAddedFade } from '../conversation/useArrivals';
import { isComposerSubmit } from './composerKeys';
import { sameSkills } from './messageChoices';
import { sameChoice, turnChoice } from './modelSource';
import { QueueTrayMotion } from './queueTrayMotion';
import type { PendingQueue } from './usePendingMessages';
import { forgetEditor, useQueueEditors } from './useQueueEditors';
import { ErrorText } from '@/components/ui/ErrorText';
import { RetryNotice } from '@/components/ui/RetryNotice';
import { PencilIcon, TrashIcon } from '@/components/ui/icons';

type Translate = ReturnType<typeof useT>;

function QueueIcon({ name }: { name: 'attachment' | 'send' }) {
  return (
    <svg
      className="h-3 w-3"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {name === 'send' ? <path d="M12 19V5M6 11l6-6 6 6" /> : null}
      {name === 'attachment' ? (
        <path d="m20 11.5-8.2 8.2a5 5 0 0 1-7.1-7.1l8.6-8.6a3.3 3.3 0 0 1 4.7 4.7l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4l7.9-7.9" />
      ) : null}
    </svg>
  );
}

function attachmentSummary(message: PendingMessageApi, t: Translate): string | null {
  const files = message.attachments ?? [];
  if (!files.length) return null;
  const bytes = files.reduce((total, file) => total + file.size_bytes, 0);
  const names = files
    .slice(0, 2)
    .map((file) => file.path.split('/').filter(Boolean).pop() ?? file.path)
    .join(', ');
  const more = files.length > 2 ? ` +${files.length - 2}` : '';
  const count =
    files.length === 1
      ? t('queue.attachmentsOne')
      : t('queue.attachmentsMany', { count: String(files.length) });
  return `${count} · ${names}${more} · ${formatFileSize(bytes)}`;
}

export function notDeliveredText(reason: string, t: Translate): string {
  if (reason === 'turn_ended') return t('queue.notDelivered.turnEnded');
  if (reason === 'unreachable') return t('queue.notDelivered.unreachable');
  return t('queue.notDelivered.other');
}

/** Why a message was not added to the run, for a refusal's `code`; else its own text. */
export function sendNowRefusal(code: string, error: string, t: Translate): string {
  if (code === 'not_running') return t('queue.sendNowRefused.notRunning');
  if (code === 'mid_turn_input_unsupported') return t('queue.sendNowRefused.unsupported');
  if (code === 'send_now_has_attachments') return t('queue.sendNowFiles');
  if (code === 'send_now_model_mismatch') return t('modelSource.sendNowMismatch');
  if (code === 'send_now_skill_mismatch') return t('queue.sendNowSkills');
  if (code === 'revision_conflict') return t('queue.conflict');
  return error;
}

/** What a waiting message's own choices are compared with. */
interface LiveTurn {
  model: string;
  modelConnectionId?: string | null;
  skillIds?: readonly number[];
}

/** Whether ``message`` named a model or source other than the live turn's. */
function choosesOtherModel(message: PendingMessageApi, liveTurn: LiveTurn | undefined): boolean {
  if (!message.model || !liveTurn) return false;
  return !sameChoice(turnChoice(liveTurn), {
    model: message.model,
    connectionId: message.model_connection_id ?? null,
  });
}

/** Whether ``message`` named other skills than the live turn's, which got its own at its start. */
function choosesOtherSkills(message: PendingMessageApi, liveTurn: LiveTurn | undefined): boolean {
  if (!message.skill_ids || !liveTurn?.skillIds) return false;
  return !sameSkills(message.skill_ids, liveTurn.skillIds);
}

/** Why ``message`` starts a run of its own instead of joining the live one. */
function ownRunReason(
  message: PendingMessageApi,
  files: unknown,
  liveTurn: LiveTurn | undefined,
  t: Translate,
): string | null {
  if (files) return t('queue.sendNowFiles');
  if (choosesOtherModel(message, liveTurn)) return t('modelSource.sendNowMismatch');
  if (choosesOtherSkills(message, liveTurn)) return t('queue.sendNowSkills');
  return null;
}

/**
 * Whether the list is shut: as the reader last chose, else shut on a compact card or a phone. One
 * message `alone` on a phone is a line itself, with no heading to open it by. Another that comes
 * while the reader is `editing` one there leaves the list open.
 */
function useFold(onCompactCard: boolean, count: number, alone: boolean, editing: boolean) {
  const phone = usePhone();
  const compact = onCompactCard || (phone && count > 1 && !editing);
  const [chosen, setChosen] = useState<boolean | null>(null);
  const shut = !(phone && alone) && (chosen ?? compact);
  return {
    shut,
    /** The reader opened the list here, so it arrives; one drawn open is simply there. */
    opened: chosen === false,
    toggle: () => setChosen(!shut),
    listHeight: compact ? 'max-h-32' : 'max-h-60',
  };
}

/** A message the queue will not send until the owner edits or removes it. */
function isRefused(message: PendingMessageApi): boolean {
  return message.state === 'held' && Boolean(message.last_error);
}

function FoldedRefusal({
  messages,
  shut,
  t,
}: {
  messages: PendingMessageApi[];
  shut: boolean;
  t: Translate;
}) {
  if (!shut || !messages.some(isRefused)) return null;
  return (
    <ErrorText as="span" className="truncate text-xs">
      {t('queue.state.refused')}
    </ErrorText>
  );
}

const NOTE_MS = 10_000;

function without<T>(record: Record<string, T>, key: string): Record<string, T> {
  const next = { ...record };
  delete next[key];
  return next;
}

/** Adds the message to the run. A phone has room for its short name only. */
function SendNowButton({
  reason,
  busy,
  disabled,
  onClick,
}: {
  /** Why the message has to start a run of its own. */
  reason: string | null;
  busy: boolean;
  disabled: boolean;
  onClick: () => void;
}) {
  const t = useT();
  const phone = usePhone();
  return (
    <ActionButton
      action="send-now"
      label={t(phone ? 'queue.sendNowShort' : 'queue.sendNowLabel')}
      title={reason ?? t('queue.sendNow')}
      word={t(phone ? 'queue.sendNowShort' : 'queue.sendNow')}
      busy={busy}
      disabled={disabled || reason !== null}
      onClick={onClick}
    />
  );
}

/** Before the one message a phone shows, in place of the list's heading. */
function NextMark({ shown }: { shown: boolean }) {
  const t = useT();
  return shown ? <span className="hidden text-muted phone:inline">{t('queue.next')} </span> : null;
}

/**
 * A narrow queue leaves the action's word to its icon and tooltip. On a phone Send now, which is
 * how a message joins the run there, has its word in place of its icon.
 */
const ACTION_WORD = 'hidden [@container(min-width:30rem)]:inline';
const ACTION_BUTTON =
  'inline-flex items-center justify-center gap-1 rounded-md px-1.5 py-0.5 text-[12px] text-secondary phone:h-11 phone:min-w-10 phone:text-sm phone:font-medium phone:text-foreground ui-press enabled:hover:bg-gray-200/70 enabled:hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40 dark:enabled:hover:bg-white/10 ui-button-held';

const ACTION_ICONS = {
  edit: <PencilIcon size={12} />,
  delete: <TrashIcon size={12} />,
  'send-now': <QueueIcon name="send" />,
} as const;

function ActionButton({
  action,
  label,
  title,
  word,
  busy,
  disabled,
  onClick,
}: {
  action: keyof typeof ACTION_ICONS;
  label: string;
  title: string;
  word: string;
  /** While a change to this message is sent. */
  busy: boolean;
  disabled: boolean;
  onClick: () => void;
}) {
  const said = action === 'send-now';
  return (
    <button
      type="button"
      data-action={action}
      aria-label={label}
      title={title}
      disabled={disabled}
      aria-disabled={busy}
      onClick={() => {
        if (!busy) onClick();
      }}
      className={ACTION_BUTTON}
    >
      <span className={`contents ${said ? 'phone:hidden' : 'phone:text-base'}`}>
        {ACTION_ICONS[action]}
      </span>
      <span aria-hidden="true" className={`${ACTION_WORD} ${said ? 'phone:inline' : ''}`}>
        {word}
      </span>
    </button>
  );
}

/** A held message with no editor here: another tab has it open, or closed without letting it go. */
function OnHold({ disabled, onContinue }: { disabled: boolean; onContinue: () => void }) {
  const t = useT();
  return (
    <p className="flex flex-wrap items-center gap-x-2 pb-0.5 text-[12px] leading-4 text-amber-700 dark:text-amber-400">
      {t('queue.onHold')}
      <button
        type="button"
        aria-label={t('queue.letGoLabel')}
        disabled={disabled}
        onClick={onContinue}
        className="underline disabled:opacity-40"
      >
        {t('queue.resume')}
      </button>
    </p>
  );
}

/**
 * The messages waiting behind the running turn. Opening the editor holds a message (the queue will
 * not send past it); saving or cancelling lets it go again. A change another tab made first is
 * shown, never overwritten, and the owner's draft is kept.
 */
export function PendingMessageQueue({
  queue,
  disabled = false,
  liveTurn,
  compact = false,
}: {
  queue: PendingQueue;
  /** The conversation cannot take changes (archived, context lost). */
  disabled?: boolean;
  /**
   * The running turn's model, source and skills. A message that chose others cannot be sent into
   * it: it would be answered and billed where the owner did not choose, or without its skills. The
   * server refuses it too.
   */
  liveTurn?: LiveTurn;
  /** One line, the count and any pause, until the reader opens the list. */
  compact?: boolean;
}) {
  const t = useT();
  const listId = useId();
  const [editors, setEditors] = useQueueEditors(queue.messages);
  const [notice, setNotice] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const known = new Set(queue.messages.map((message) => message.id));
  // Sent or removed while its editor was open: the text the owner typed is kept.
  const orphans = Object.keys(editors).filter((id) => !known.has(id));

  useEffect(() => {
    if (!queue.pausedReason) setNotice(null);
  }, [queue.pausedReason]);

  const openEditor = useCallback(
    async (message: PendingMessageApi) => {
      setNotice(null);
      const held = message.state === 'held' ? null : await queue.hold(message);
      if (held && !held.ok) {
        setNotice(held.current ? t('queue.conflict') : held.error);
        return;
      }
      const revision = held?.result.pending?.revision ?? message.revision;
      setEditors((current) => ({
        ...current,
        [message.id]: {
          draft: message.prompt,
          original: message.prompt,
          revision,
          saving: false,
          note: null,
        },
      }));
    },
    [queue, setEditors, t],
  );

  const settle = useCallback(
    async (message: PendingMessageApi, prompt: string | null) => {
      const editor = editors[message.id];
      if (!editor || editor.saving) return;
      if (prompt !== null && !prompt.trim()) {
        setEditors((current) => ({
          ...current,
          [message.id]: { ...editor, note: t('queue.emptyPrompt') },
        }));
        return;
      }
      setEditors((current) => ({ ...current, [message.id]: { ...editor, saving: true } }));
      const written = { ...message, revision: editor.revision };
      const result =
        prompt === null ? await queue.release(written) : await queue.save(written, prompt.trim());
      if (result.ok) {
        forgetEditor(message.id);
        setEditors((current) => without(current, message.id));
        return;
      }
      setEditors((current) => ({
        ...current,
        [message.id]: {
          ...(current[message.id] ?? editor),
          // The owner has now been shown what won, so saving again writes over that version.
          revision: result.current?.revision ?? editor.revision,
          saving: false,
          note:
            result.code === 'revision_conflict'
              ? t('queue.conflict')
              : result.code === 'pending_message_not_found'
                ? t('queue.gone')
                : result.error,
        },
      }));
    },
    [editors, queue, setEditors, t],
  );

  const remove = useCallback(
    async (message: PendingMessageApi) => {
      setNotice(null);
      const result = await queue.remove(message);
      if (!result.ok) {
        setNotice(result.code === 'revision_conflict' ? t('queue.conflict') : result.error);
        return;
      }
      setEditors((current) => without(current, message.id));
      toast.success(t('queue.removed'));
    },
    [queue, setEditors, t],
  );

  const letGo = useCallback(
    async (message: PendingMessageApi) => {
      setNotice(null);
      const result = await queue.release(message);
      if (!result.ok)
        setNotice(result.code === 'revision_conflict' ? t('queue.conflict') : result.error);
    },
    [queue, t],
  );

  const resume = useCallback(async () => {
    setNotice(null);
    const result = await queue.resume();
    if (!result.ok) setNotice(result.error);
  }, [queue]);

  const sendNow = useCallback(
    async (message: PendingMessageApi) => {
      setNotice(null);
      setNotes((current) => without(current, message.id));
      const result = await queue.sendNow(message);
      if (!result.ok) {
        setNotice(sendNowRefusal(result.code, result.error, t));
        return;
      }
      const reason = result.result.not_delivered_reason;
      if (reason)
        setNotes((current) => ({ ...current, [message.id]: notDeliveredText(reason, t) }));
    },
    [queue, t],
  );

  useEffect(() => {
    const ids = Object.keys(notes);
    if (!ids.length) return undefined;
    const timer = setTimeout(() => setNotes({}), NOTE_MS);
    return () => clearTimeout(timer);
  }, [notes]);

  const count = queue.messages.length;
  const listed = count > 0 || orphans.length > 0;
  const alone = count === 1 && orphans.length === 0 && !queue.pausedReason;
  const fold = useFold(compact, count, alone, Object.keys(editors).length > 0);
  const shown = listed || Boolean(queue.pausedReason || queue.refreshError);

  // Whether the queue was read by the last update, for the tray's motion.
  const read = useRef(false);
  useLayoutEffect(() => {
    read.current = queue.loaded;
  }, [queue.loaded]);

  // A message that joins a queue on screen fades in; the first arrives with
  // the tray (`QueueTrayMotion`), and one that is sent or removed just goes.
  const list = useRef<HTMLUListElement>(null);
  const messageIds = useMemo(
    () => queue.messages.map((message) => String(message.id)),
    [queue.messages],
  );
  useAddedFade(list, 'data-message-id', messageIds, { ready: queue.loaded && shown });

  if (!shown) return null;

  return (
    <section
      aria-label={t('queue.region')}
      data-testid="pending-message-queue"
      className="mb-2 overflow-hidden [container-type:inline-size] rounded-xl border border-gray-200/80 bg-surface shadow-[0_8px_24px_-20px_rgba(17,24,39,0.35)] phone:rounded-2xl dark:border-white/10"
    >
      {queue.refreshError && (
        <RetryNotice
          layout="inline"
          tone="warning"
          className="px-3 py-2 text-xs"
          message={queue.loaded ? t('common.refreshFailed') : queue.refreshError}
          onRetry={() => void queue.refresh()}
        />
      )}
      {/* On a phone one message that waits is a line of its own, which says what it is. */}
      <div
        className={`flex min-h-[30px] items-center gap-2 px-3 pt-1 phone:min-h-11 phone:py-0 ${
          alone ? 'phone:hidden' : ''
        }`}
      >
        {listed ? (
          <>
            <button
              type="button"
              aria-expanded={!fold.shut}
              aria-controls={listId}
              onClick={fold.toggle}
              className="-ml-1 flex shrink-0 items-center gap-1 rounded-md px-1 py-0.5 text-xs text-secondary ui-press-wide hover:text-foreground phone:min-h-11 phone:text-sm"
            >
              <DisclosureChevron open={!fold.shut} />
              {count === 1 ? t('queue.countOne') : t('queue.countMany', { count: String(count) })}
            </button>
            <FoldedRefusal messages={queue.messages} shut={fold.shut} t={t} />
          </>
        ) : null}
        {queue.pausedReason ? (
          <div role="status" className="ml-auto flex min-w-0 items-center gap-2">
            <span className="truncate text-xs text-amber-600 dark:text-amber-400">
              {t(`queue.paused.${queue.pausedReason}`)}
            </span>
            <Button
              size="compact"
              data-action="resume"
              aria-label={t('queue.resumeLabel')}
              disabled={disabled}
              held={queue.resuming}
              onClick={() => void resume()}
              className="shrink-0"
            >
              {t('queue.resume')}
            </Button>
          </div>
        ) : null}
      </div>
      {listed && !fold.shut ? (
        <ul
          ref={list}
          id={listId}
          className={`${fold.listHeight} overflow-y-auto px-1.5 pb-1.5 ${fold.opened ? 'ui-arrive' : ''}`}
        >
          {queue.messages.map((message) => {
            const editor = editors[message.id];
            const refused = isRefused(message);
            const busy = queue.busyIds.has(message.id);
            const locked = message.state === 'sending' || disabled;
            const files = attachmentSummary(message, t);
            if (editor) {
              return (
                <li
                  key={message.id}
                  data-message-id={message.id}
                  className="my-0.5 rounded-lg bg-gray-50 px-2 py-2 dark:bg-white/[0.04]"
                >
                  {message.prompt !== editor.original ? (
                    <p className="mb-1.5 flex min-w-0 gap-1.5 text-[12px] text-secondary">
                      <span className="shrink-0">{t('queue.latest')}</span>
                      <span className="truncate text-gray-700 dark:text-gray-200">
                        {message.prompt}
                      </span>
                    </p>
                  ) : null}
                  {refused ? (
                    <ErrorText className="mb-1.5 text-[12px]">
                      {t('queue.state.refused')} · {message.last_error}
                    </ErrorText>
                  ) : null}
                  <textarea
                    autoFocus={!editor.returned}
                    rows={Math.min(6, Math.max(2, editor.draft.split('\n').length))}
                    value={editor.draft}
                    disabled={editor.saving}
                    aria-label={t('queue.editLabel')}
                    onChange={(event) => {
                      const draft = event.target.value;
                      setEditors((current) => ({
                        ...current,
                        [message.id]: { ...(current[message.id] ?? editor), draft },
                      }));
                    }}
                    onKeyDown={(event) => {
                      if (event.key === 'Escape' && !isComposingText(event.nativeEvent)) {
                        event.preventDefault();
                        void settle(message, null);
                        return;
                      }
                      if (!isComposerSubmit(event)) return;
                      event.preventDefault();
                      void settle(message, editor.draft);
                    }}
                    className="w-full resize-none rounded-md border border-gray-200 bg-white px-2 py-1.5 text-xs leading-5 text-gray-900 max-md:[@media(pointer:coarse)]:text-base/5 focus:border-focus focus:outline-none focus:ring-1 focus:ring-focus dark:border-white/10 dark:bg-gray-950 dark:text-gray-50"
                  />
                  <div className="mt-1.5 flex items-center gap-1.5">
                    <span className="min-w-0 flex-1 truncate text-[12px] text-secondary">
                      {t('queue.editHint')}
                      <span className="[@media(pointer:coarse)]:hidden">
                        {` · ${t('queue.editKeys')}`}
                      </span>
                    </span>
                    <Button
                      look="ghost"
                      size="compact"
                      data-action="cancel"
                      held={editor.saving}
                      onClick={() => void settle(message, null)}
                    >
                      {t('queue.cancelEdit')}
                    </Button>
                    <Button
                      look="primary"
                      size="compact"
                      data-action="save"
                      busy={editor.saving}
                      onClick={() => void settle(message, editor.draft)}
                    >
                      {editor.saving ? t('queue.saving') : t('queue.save')}
                    </Button>
                  </div>
                  {editor.note ? (
                    <ErrorText role="alert" className="mt-1.5 text-[12px]">
                      {editor.note}
                    </ErrorText>
                  ) : null}
                </li>
              );
            }
            const sending = message.state === 'sending';
            return (
              <li
                key={message.id}
                data-message-id={message.id}
                className="group flex items-start gap-2 rounded-lg px-2 py-1 transition-colors hover:bg-gray-100/70 phone:gap-0 phone:py-0 phone:pr-0 dark:hover:bg-white/[0.05]"
              >
                <div className="min-w-0 flex-1">
                  <p
                    title={message.prompt}
                    className="truncate text-xs leading-6 text-gray-700 phone:text-sm phone:leading-[44px] dark:text-gray-200"
                  >
                    <NextMark shown={alone} />
                    {message.prompt}
                  </p>
                  {refused ? (
                    <ErrorText className="pb-0.5 text-[12px] leading-4">
                      {t('queue.state.refused')} · {message.last_error}
                    </ErrorText>
                  ) : null}
                  {message.state === 'held' && !refused ? (
                    <OnHold disabled={disabled || busy} onContinue={() => void letGo(message)} />
                  ) : null}
                  {notes[message.id] ? (
                    <p
                      role="status"
                      className="pb-0.5 text-[12px] leading-4 text-amber-700 dark:text-amber-400"
                    >
                      {notes[message.id]}
                    </p>
                  ) : null}
                </div>
                {files ? (
                  <span
                    title={files}
                    className="flex h-6 shrink-0 items-center gap-0.5 text-[12px] text-muted phone:h-11"
                  >
                    <QueueIcon name="attachment" />
                    {message.attachments?.length}
                  </span>
                ) : null}
                {sending ? (
                  <span
                    title={t('queue.state.sendingTitle')}
                    className="flex h-6 shrink-0 items-center text-[12px] text-sky-600 phone:h-11 phone:pr-2 dark:text-sky-400"
                  >
                    {t('queue.state.sending')}
                  </span>
                ) : null}
                <div className="flex h-6 shrink-0 items-center gap-0.5 phone:h-11">
                  <ActionButton
                    action="edit"
                    label={t('queue.editLabel')}
                    title={t('queue.edit')}
                    word={t('queue.edit')}
                    busy={busy}
                    disabled={locked}
                    onClick={() => void openEditor(message)}
                  />
                  <ActionButton
                    action="delete"
                    label={t('queue.deleteLabel')}
                    title={t('queue.delete')}
                    word={t('queue.delete')}
                    busy={busy}
                    disabled={locked}
                    onClick={() => void remove(message)}
                  />
                  {queue.canSendNow ? (
                    <SendNowButton
                      reason={ownRunReason(message, files, liveTurn, t)}
                      busy={busy}
                      disabled={locked || message.state !== 'queued'}
                      onClick={() => void sendNow(message)}
                    />
                  ) : null}
                </div>
              </li>
            );
          })}
          {orphans.map((id) => (
            <li
              key={id}
              data-message-id={id}
              className="my-0.5 rounded-lg bg-gray-50 px-2 py-2 dark:bg-white/[0.04]"
            >
              <p className="text-[12px] text-secondary">{t('queue.gone')}</p>
              <textarea
                rows={2}
                readOnly
                value={editors[id].draft}
                aria-label={t('queue.editLabel')}
                className="mt-1.5 w-full resize-none rounded-md border border-gray-200 bg-white px-2 py-1.5 text-xs leading-5 text-gray-600 dark:border-white/10 dark:bg-gray-950 dark:text-gray-300"
              />
              <div className="mt-1 flex justify-end">
                <Button
                  look="ghost"
                  size="compact"
                  onClick={() => setEditors((current) => without(current, id))}
                >
                  {t('queue.dismiss')}
                </Button>
              </div>
            </li>
          ))}
        </ul>
      ) : null}
      {notice ? (
        <ErrorText role="alert" className="px-3 pb-2 text-[12px]">
          {notice}
        </ErrorText>
      ) : null}
      <QueueTrayMotion read={read} />
    </section>
  );
}
