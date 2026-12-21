'use client';

import type { FormEvent, MutableRefObject } from 'react';

import type { AgentConfigApi } from '@/lib/api/agents';
import { useT } from '@/components/providers/LocaleProvider';
import { Tooltip } from '@/components/ui/Tooltip';
import { AttachmentStrip } from '../attachments/AttachmentStrip';
import type { useAttachments } from '../attachments/useAttachments';
import { ComposerSendButton, ComposerTextarea } from '../composer/ConversationComposer';
import type { useOfferedEffort } from '../composer/effort';
import { EffortPicker } from '../composer/EffortPicker';
import { choiceLabel, type ModelChoice, type turnModelPicker } from '../composer/modelSource';
import { Picker } from '../composer/Picker';
import { sideChatBusy } from './sideChatState';

/**
 * The side chat's message box: its attachments, the draft, the model and
 * effort pickers (or the model it inherits), and its stop and send buttons.
 */
export function SideChatComposer({
  send,
  attachments,
  draft,
  setDraft,
  userId,
  ready,
  unavailable,
  submitting,
  submission,
  picker,
  pickedModel,
  pickedEffort,
  model,
  effort,
  effortChoice,
  config,
  runtime,
  modelUnavailable,
  running,
  stopping,
  stop,
  active,
  status,
}: {
  send: (event: FormEvent<HTMLFormElement>) => Promise<void>;
  attachments: Pick<
    ReturnType<typeof useAttachments>,
    'entries' | 'remove' | 'onPaste' | 'uploading'
  >;
  draft: string;
  setDraft: (draft: string) => void;
  userId?: string;
  ready: boolean;
  unavailable: boolean;
  submitting: boolean;
  /** Set while a message is on its way; a paste then stages no attachment. */
  submission: MutableRefObject<boolean>;
  picker: ReturnType<typeof turnModelPicker>;
  /** Set once the owner picks a model, so the loaded turn's model does not replace it. */
  pickedModel: MutableRefObject<boolean>;
  /** Set once the owner picks an effort, so the loaded turn's effort does not replace it. */
  pickedEffort: MutableRefObject<boolean>;
  model: ModelChoice;
  effort: string;
  effortChoice: ReturnType<typeof useOfferedEffort>;
  config: AgentConfigApi | null;
  runtime: string;
  modelUnavailable: boolean;
  running: boolean;
  stopping: boolean;
  stop: () => Promise<void>;
  active: boolean;
  status: string;
}) {
  const t = useT();
  return (
    <form
      onSubmit={(event) => void send(event)}
      className="rounded-xl border border-gray-200 bg-white focus-within:border-focus focus-within:ring-1 focus-within:ring-focus dark:border-white/10 dark:bg-gray-900"
    >
      <AttachmentStrip
        entries={attachments.entries}
        onRemove={attachments.remove}
        disabled={unavailable || submitting}
      />
      <ComposerTextarea
        aria-label={t('sideChat.message')}
        placeholder={t('sideChat.message')}
        rows={2}
        value={draft}
        disabled={unavailable || !userId}
        onChange={(event) => setDraft(event.target.value)}
        onPaste={(event) => {
          if (!ready || unavailable || !userId || submission.current) return;
          attachments.onPaste(event);
        }}
        className="w-full resize-none rounded-t-xl border-0 bg-transparent px-4 pt-3 text-sm leading-relaxed text-gray-900 placeholder:text-muted focus:outline-none focus:ring-0 dark:text-gray-50"
      />
      <div className="flex flex-wrap items-center gap-0.5 px-2.5 pb-1.5">
        {picker ? (
          <>
            <Picker
              label={t('sideChat.model')}
              {...picker}
              onChange={(value) => {
                pickedModel.current = true;
                picker.onChange(value);
              }}
            />
            <EffortPicker
              compact={false}
              label={t('sideChat.effort')}
              value={effort}
              offer={effortChoice.offer}
              connectionId={model.connectionId}
              dropped={effortChoice.dropped}
              onChange={(value) => {
                pickedEffort.current = true;
                effortChoice.choose(value);
              }}
            />
          </>
        ) : (
          <span className="min-w-0 flex-1 truncate text-xs text-gray-500 dark:text-gray-400">
            {choiceLabel(config, model, t, { runtime, unavailable: modelUnavailable })}
          </span>
        )}
        {running ? <span className="text-xs text-muted">{t('sideChat.queued')}</span> : null}
        <div className="ml-auto flex shrink-0 items-center gap-1">
          {running ? (
            <Tooltip content={t('sideChat.stop')}>
              <button
                type="button"
                aria-label={t('sideChat.stop')}
                disabled={stopping}
                onClick={() => void stop()}
                className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-gray-900 text-white disabled:opacity-40 dark:bg-gray-100 dark:text-gray-900"
              >
                <span className="h-2.5 w-2.5 rounded-sm bg-current" />
              </button>
            </Tooltip>
          ) : null}
          <ComposerSendButton
            label={t('sideChat.send')}
            title={t('sideChat.sendHint')}
            busy={sideChatBusy(submitting, active, status)}
            disabled={
              !ready ||
              unavailable ||
              modelUnavailable ||
              !draft.trim() ||
              submitting ||
              attachments.uploading
            }
          />
        </div>
      </div>
    </form>
  );
}
