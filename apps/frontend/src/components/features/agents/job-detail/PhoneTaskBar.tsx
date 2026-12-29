'use client';

import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { IconButton } from '@/components/ui/IconButton';
import { MoreIcon } from '@/components/ui/icons';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { useAfterClose } from '@/components/ui/useAfterClose';
import { onDemand } from '@/lib/onDemand';
import { whenIdle } from '@/lib/whenIdle';
import { RenameTaskDialog } from '../conversation/RenameTaskDialog';
import { useTaskActions } from '../conversation/useTaskActions';
import { BarContent, PhoneBar } from '../phoneBar';
import { VIEW_LABELS } from './HeaderControls';
import { NEXT_TURN, type JobDetailHeaderProps } from './JobDetailHeader';
import { RunLine, RunMark } from './RunLine';
import type { TaskSheetProps } from './TaskSheet';
import { useFirstSeen } from './useRunStatus';

const PART_TITLE = 'task-part-title';

const Sheet = onDemand<TaskSheetProps>(
  async () => (await import('./TaskSheet')).TaskSheet,
  ({ title, onClose }, waiting) => (
    <WaitingSheet title={title} onClose={onClose}>
      <PartWaiting {...waiting} />
    </WaitingSheet>
  ),
);

function WaitingSheet({
  title,
  onClose,
  children,
}: {
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const t = useT();
  return (
    <DialogFrame
      sheet
      ground="cards"
      standIn
      title={title}
      closeLabel={t('taskActions.close')}
      onClose={onClose}
    >
      {children}
    </DialogFrame>
  );
}

/** Puts the focus on the name of a part that opened, and on "..." as the reader comes back. */
function usePartFocus(part: string | null, more: { readonly current: HTMLElement | null }) {
  const last = useRef(part);
  useEffect(() => {
    if (last.current === part) return;
    last.current = part;
    (part ? document.getElementById(PART_TITLE) : more.current)?.focus({ preventScroll: true });
  }, [more, part]);
}

/**
 * A task's title and state in a phone's one bar. Everything else that the header of a wider window
 * shows is in the sheet that "..." opens (`TaskSheet`).
 */
export function PhoneTaskBar({ onRename, ...header }: JobDetailHeaderProps) {
  const { panels, job, title } = header;
  const t = useT();
  // A list or a step that the sheet opened gives the focus back to the same button.
  const more = header.activityToggleRef;
  const [open, setOpen] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const close = useCallback(() => setOpen(false), []);
  const actions = useTaskActions({
    job,
    open,
    onRename,
    onDone: () => {
      setOpen(false);
      setRenaming(false);
    },
  });
  const afterClose = useAfterClose(open);
  useEffect(() => whenIdle(() => void Sheet.load().catch(() => undefined)), []);
  const { tab, setTab } = panels;
  const part = tab === 'chat' ? null : tab;
  usePartFocus(part, more);
  const turn = header.sending ? NEXT_TURN : job;
  const run = header.sending ? 'queued' : header.run;
  const seenAt = useFirstSeen(turn.id);
  const status = <RunLine {...{ job, turn, run, seenAt }} />;
  return (
    <>
      <PhoneBar>
        <BarContent
          back={part && { label: t('jobPage.backToChat'), onBack: () => setTab('chat') }}
          titleId={part ? PART_TITLE : undefined}
          title={part ? <span className="capitalize">{t(VIEW_LABELS[part])}</span> : title}
          line={
            part ? (
              <>
                <RunMark run={run} />
                <span className="truncate">{title}</span>
              </>
            ) : (
              status
            )
          }
        >
          <IconButton
            ref={more}
            label={t('taskActions.options')}
            aria-haspopup="dialog"
            aria-expanded={open}
            onClick={() => {
              actions.clear();
              setOpen(true);
            }}
          >
            <MoreIcon size={20} />
          </IconButton>
        </BarContent>
      </PhoneBar>
      {open ? (
        <Sheet
          {...header}
          status={part ? status : null}
          returnFocus={more}
          actions={actions}
          onRename={() => setRenaming(true)}
          onClose={close}
          leaveFor={(act) => {
            afterClose(act);
            close();
          }}
        />
      ) : null}
      {renaming ? (
        <RenameTaskDialog
          name={title}
          actions={actions}
          returnFocus={more}
          onClose={() => {
            setRenaming(false);
            actions.clear();
          }}
        />
      ) : null}
    </>
  );
}
