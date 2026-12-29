'use client';

import { useEffect, useId, useRef, useState, type ComponentProps, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { IconButton } from '@/components/ui/IconButton';
import { BackIcon } from '@/components/ui/icons';
import { SHEET_CARD, SheetGroup, SheetRow } from '@/components/ui/SheetList';
import { useBackCloses } from '@/lib/backCloses';
import type { TranslationKey } from '@/lib/i18n/translate';
import { GoalIcon } from '../goal/GoalIcon';
import { SkillIcon } from '../skills/SkillDialog';
import { FILE_ICON, MCP_ICON, RowIcon, SSH_ICON, type PlusMenuProps } from './ComposerPlusMenu';
import type { turnModelPicker } from './modelSource';
import { OptionsIcon } from './OptionsIcon';
import { McpSubmenu, PickerList, ReasoningChoice, SshSubmenu } from './popupParts';

/** What a task's message box has beside its text on a wider screen. */
export interface MessageOptions {
  /** Absent with no model to choose. */
  model: ReturnType<typeof turnModelPicker>;
  /** Absent without a runnable model to ask about. */
  reasoning: Omit<ComponentProps<typeof ReasoningChoice>, 'name'> | null;
  onOpenOptions: () => void;
  /** Gets a control that opens the sheet at its models, for `/model`. */
  modelRef: (element: HTMLButtonElement | null) => void;
}

type Page = 'model' | 'mcp' | 'ssh';

const TITLES: Record<Page, TranslationKey> = {
  model: 'composer.model',
  mcp: 'attach.mcp',
  ssh: 'attach.ssh',
};

const MODEL_ICON = (
  <RowIcon>
    <path d="m12 3 8 4.5v9L12 21l-8-4.5v-9L12 3Zm0 9 8-4.5M12 12 4 7.5m8 4.5v9" />
  </RowIcon>
);

/** One page of the sheet at a time, as tall as the first one, so that the sheet stays still. */
function useSheetPages(first: Page | null) {
  const [page, setPage] = useState(first);
  const [height, setHeight] = useState<number>();
  const list = useRef<HTMLDivElement>(null);
  const back = useRef<HTMLButtonElement>(null);
  const left = useRef(page);
  const rows = useRef<Partial<Record<Page, HTMLButtonElement | null>>>({});
  useEffect(() => {
    if (left.current === page) return;
    const row = left.current && rows.current[left.current];
    left.current = page;
    (page ? back.current : row)?.focus({ preventScroll: true });
  }, [page]);
  const leave = () => setPage(null);
  useBackCloses(page !== null && page !== first, leave);
  return {
    page,
    height,
    list,
    back,
    leave,
    /** For the row that opens `to`; `before` reads what that page shows. */
    row: (to: Page, before?: () => void) => ({
      opens: true,
      rowRef: (element: HTMLButtonElement | null) => {
        rows.current[to] = element;
      },
      onClick: () => {
        before?.();
        setHeight(list.current?.offsetHeight);
        setPage(to);
      },
    }),
  };
}

/**
 * What the + button opens on a phone, where a task's message box is one row: what can be added to
 * the message, and the model, the reasoning and the prompt options that have a control of their own
 * on a wider screen.
 */
export function PlusSheet({
  first,
  onClose,
  leaveFor,
  onPickFile,
  onOpenSkills,
  skillSummary,
  onOpenGoal,
  mcp,
  mcpBlockedReason,
  onMcpPermissions,
  ssh,
  model,
  reasoning,
  onOpenOptions,
}: Omit<PlusMenuProps, 'onFiles' | 'goalSummary'> &
  Omit<MessageOptions, 'modelRef'> & {
    /** The page it opens at; its first for `null`. */
    first: Page | null;
    onClose: () => void;
    /** Closes the sheet, then does what needs the page behind it awake. */
    leaveFor: (act: () => void) => void;
    onPickFile: () => void;
  }) {
  const t = useT();
  const id = useId();
  const { page, height, list, back, leave, row } = useSheetPages(first);
  const waitingId = `${id}-waiting`;
  const shown: Record<Page, () => ReactNode> = {
    model: () =>
      model ? (
        <PickerList
          waitingId={waitingId}
          id={`${id}-model`}
          label={t(TITLES.model)}
          {...model}
          onChoose={(option) => {
            model.onChange(option);
            onClose();
          }}
        />
      ) : null,
    mcp: () => (
      <McpSubmenu
        waitingId={waitingId}
        choices={mcp.choices}
        loading={mcp.loading}
        error={mcp.error}
        onRetry={mcp.reload}
        onToggle={(choice, on) => mcp.toggle(choice.connection, on)}
        onPermissions={onMcpPermissions && (() => leaveFor(onMcpPermissions))}
      />
    ),
    ssh: () =>
      ssh ? (
        <SshSubmenu
          waitingId={waitingId}
          choices={ssh.choices}
          loading={ssh.loading}
          saving={ssh.saving}
          error={ssh.error}
          onRetry={ssh.reload}
          onToggle={(choice, on) => ssh.toggle(choice.id, on)}
        />
      ) : null,
  };
  return (
    <DialogFrame
      sheet
      ground="cards"
      title={t(page ? TITLES[page] : 'attach.open')}
      closeLabel={t('attach.close')}
      onClose={onClose}
      back={
        page ? (
          <IconButton
            ref={back}
            label={t('attach.back')}
            onClick={leave}
            className="-ml-2.5 -mr-2.5"
          >
            <BackIcon />
          </IconButton>
        ) : undefined
      }
    >
      {page ? (
        <div
          key={page}
          style={{ minHeight: height && `min(${height}px, 70dvh)` }}
          className="ui-enter flex max-h-[70dvh] flex-col"
        >
          <div
            className={`${SHEET_CARD} mt-3 flex min-h-0 flex-col [&_[role=option]]:min-h-12 [&_[role=option]]:text-base`}
          >
            {shown[page]()}
          </div>
        </div>
      ) : (
        <div ref={list} className="flow-root">
          {model ? (
            <SheetGroup>
              <SheetRow
                icon={MODEL_ICON}
                label={t(TITLES.model)}
                detail={model.optionLabels[model.value] ?? model.value}
                {...row('model')}
              />
            </SheetGroup>
          ) : null}
          {reasoning ? (
            <div className="my-4">
              <p
                aria-hidden="true"
                className="mb-1.5 px-1 text-[13px] leading-[18px] text-secondary"
              >
                {t('composer.reasoning')}
              </p>
              <ReasoningChoice name={`${id}-reasoning`} {...reasoning} />
            </div>
          ) : null}
          <SheetGroup label={t('attach.add')}>
            <SheetRow
              icon={FILE_ICON}
              label={t('attach.photoOrFile')}
              onClick={() => {
                onPickFile();
                onClose();
              }}
            />
            <SheetRow
              icon={<SkillIcon className="h-5 w-5 shrink-0" />}
              label={t('attach.skills')}
              detail={skillSummary === '0' ? '' : skillSummary}
              opens
              onClick={() => leaveFor(onOpenSkills)}
            />
            <SheetRow
              icon={MCP_ICON}
              label={t('attach.mcp')}
              detail={mcp.count || ''}
              note={mcpBlockedReason}
              {...row('mcp')}
              {...(mcpBlockedReason
                ? { opens: false, 'aria-disabled': true, onClick: undefined }
                : undefined)}
            />
            {ssh ? (
              <SheetRow
                icon={SSH_ICON}
                label={t('attach.ssh')}
                detail={ssh.count || ''}
                {...row('ssh', ssh.reload)}
              />
            ) : null}
            {onOpenGoal ? (
              <SheetRow
                icon={<GoalIcon className="h-5 w-5" />}
                label={t('attach.goal')}
                onClick={() => leaveFor(onOpenGoal)}
              />
            ) : null}
          </SheetGroup>
          <SheetGroup>
            <SheetRow
              icon={<OptionsIcon />}
              label={t('composer.options')}
              opens
              onClick={() => leaveFor(onOpenOptions)}
            />
          </SheetGroup>
        </div>
      )}
    </DialogFrame>
  );
}
