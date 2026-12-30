'use client';

import type { FormEvent, MutableRefObject } from 'react';

import type { AgentConfigApi } from '@/lib/api/agents';
import { useT } from '@/components/providers/LocaleProvider';
import { Tooltip } from '@/components/ui/Tooltip';
import { useTouchScreen } from '@/lib/touchScreen';
import { AttachmentStrip } from '../attachments/AttachmentStrip';
import type { useAttachments } from '../attachments/useAttachments';
import { useFileDrop } from '../attachments/useFileDrop';
import { ComposerSendButton, ComposerTextarea } from '../composer/ConversationComposer';
import { useDraftTextBox, type ComposerDraftStore } from '../composer/useComposerDraft';
import { focusAfterSend } from '../composer/useMessageSend';
import type { useOfferedEffort } from '@/components/features/agents/models/effort';
import { EffortPicker } from '../composer/EffortPicker';
import { choiceLabel, type ModelChoice, type turnModelPicker } from '../composer/modelSource';
import { Picker } from '../composer/Picker';
import { usePhone } from '@/lib/phoneScreen';
import { sideChatBusy } from './sideChatState';

export function SideChatComposer({
  send,
  attachments,
  onError,
  draft,
  box,
  waiting,
  text,
  userId,
  ready,
  unavailable,
  submitting,
  picker,
  pickedModel,
  pickedEffort,
  model,
  effort,
  effortChoice,
  config,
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
    'entries' | 'remove' | 'onPaste' | 'addDropped' | 'uploading'
  >;
  onError: (error: string | null) => void;
  draft: ComposerDraftStore;
  box: MutableRefObject<HTMLTextAreaElement | null>;
  /** What the box holds goes once the server is back. */
  waiting: boolean;
  /** What the draft says now. */
  text: string;
  userId?: string;
  ready: boolean;
  unavailable: boolean;
  submitting: boolean;
  picker: ReturnType<typeof turnModelPicker>;
  /** Set once the owner picks one, so the loaded turn's does not replace it. */
  pickedModel: MutableRefObject<boolean>;
  /** Set once the owner picks one, so the loaded turn's does not replace it. */
  pickedEffort: MutableRefObject<boolean>;
  model: ModelChoice;
  effort: string;
  effortChoice: ReturnType<typeof useOfferedEffort>;
  config: AgentConfigApi | null;
  modelUnavailable: boolean;
  running: boolean;
  stopping: boolean;
  stop: () => Promise<void>;
  active: boolean;
  status: string;
}) {
  const t = useT();
  const boxRef = useDraftTextBox(draft, box);
  const touch = useTouchScreen();
  // There the two pickers are their values alone, so that Send stands beside them.
  const phone = usePhone();
  /** Whether a paste or a drop attaches its files. */
  const takesFiles = ready && !unavailable && Boolean(userId) && !submitting;
  const drop = useFileDrop({
    disabled: !takesFiles,
    onDrop: (files) => void attachments.addDropped(files, onError),
  });
  return (
    <form
      onSubmit={(event) => {
        focusAfterSend(box.current);
        void send(event);
      }}
      {...drop.handlers}
      className={`rounded-xl border border-border bg-surface focus-within:border-focus focus-within:ring-1 focus-within:ring-focus ${drop.className}`}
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
        textareaRef={boxRef}
        readOnly={waiting}
        disabled={unavailable || !userId}
        onChange={(event) => draft.setValue(event.target.value)}
        onPaste={(event) => {
          if (takesFiles) attachments.onPaste(event);
        }}
        className="w-full resize-none rounded-t-xl border-0 bg-transparent px-4 pt-3 text-sm leading-relaxed text-foreground placeholder:text-muted focus:outline-none focus:ring-0"
      />
      <div className="flex flex-wrap items-center gap-0.5 px-2.5 pb-1.5">
        {picker ? (
          <>
            <Picker
              label={t('sideChat.model')}
              compact={phone}
              {...picker}
              onChange={(value) => {
                pickedModel.current = true;
                picker.onChange(value);
              }}
            />
            <EffortPicker
              compact={phone}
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
          <span className="min-w-0 flex-1 truncate text-xs text-secondary">
            {choiceLabel(config, model, t, { unavailable: modelUnavailable })}
          </span>
        )}
        {running ? <span className="text-xs text-muted">{t('sideChat.queued')}</span> : null}
        <div className="ml-auto flex shrink-0 items-center gap-1">
          {running ? (
            <Tooltip content={t('sideChat.stop')}>
              <button
                type="button"
                aria-label={t('sideChat.stop')}
                aria-disabled={stopping}
                onClick={() => {
                  if (!stopping) void stop();
                }}
                className="ui-icon-button ui-button-secondary shrink-0 ui-button-held"
              >
                <span className="h-2.5 w-2.5 rounded-sm bg-current" />
              </button>
            </Tooltip>
          ) : null}
          <ComposerSendButton
            label={t('sideChat.send')}
            title={t(touch ? 'sideChat.send' : 'sideChat.sendHint')}
            busy={sideChatBusy(submitting, active, status)}
            disabled={
              !ready ||
              unavailable ||
              modelUnavailable ||
              !text.trim() ||
              submitting ||
              attachments.uploading
            }
          />
        </div>
      </div>
    </form>
  );
}
