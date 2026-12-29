'use client';

import Link from 'next/link';
import { useId, type ReactNode, type RefObject } from 'react';
import { useT } from '@/components/providers';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { ErrorText } from '@/components/ui/ErrorText';
import {
  DownloadIcon,
  FolderIcon,
  PencilIcon,
  PlusIcon,
  TerminalIcon,
  TrashIcon,
} from '@/components/ui/icons';
import { SegmentedControl } from '@/components/ui/SegmentedControl';
import { SHEET_CARD, SheetGroup, SheetRow } from '@/components/ui/SheetList';
import { Spinner } from '@/components/ui/Spinner';
import { Switch } from '@/components/ui/Switch';
import { isNamedProject, isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { RowIcon } from '../composer/ComposerPlusMenu';
import { ActivityIcon } from '../conversation/ActivityWindow';
import { BoxesIcon } from '../conversation/SubagentPane';
import type { TaskActions } from '../conversation/useTaskActions';
import { ForkedFrom } from '../fork/ForkedFrom';
import { FORK_WORDS } from '../fork/ForkMenuItem';
import { SharedWorkspaceBadge } from '../fork/ForkParent';
import { isLiveRunState } from '../runState';
import { projectTitle } from '../sidebar/conversations';
import { ArchiveIcon } from '../sidebar/ArchiveControls';
import { PinIcon } from '../sidebar/TaskRowMenu';
import { taskList } from '../taskList';
import { shownChangeCount, useChangeCount } from '../workspace/changeCount';
import type { WorkspaceTab } from '../workspace/useWorkspaceTabs';
import { TAB_GLYPHS } from '../workspace/WorkspaceTabBar';
import { useContextSize } from './ContextMeter';
import { VIEW_LABELS } from './HeaderControls';
import type { JobDetailHeaderProps } from './JobDetailHeader';
import { useStopsBelow } from './useStopsBelow';

export interface TaskSheetProps extends JobDetailHeaderProps {
  actions: TaskActions;
  /** What runs, where the bar behind the sheet has only its mark. */
  status: ReactNode;
  returnFocus: RefObject<HTMLButtonElement>;
  /** Opens the dialog that asks for the new name. */
  onRename: () => void;
  onClose: () => void;
  /** Closes the sheet, then does what needs the page behind it awake. */
  leaveFor: (act: () => void) => void;
}

/** One part of the task, by its icon, its name and the figure it is opened for. */
function PartTile({
  icon,
  label,
  current = false,
  figure,
  onOpen,
}: {
  icon: ReactNode;
  label: string;
  /** The page shows it now. */
  current?: boolean;
  figure?: ReactNode;
  onOpen: () => void;
}) {
  return (
    <button
      type="button"
      aria-current={current ? 'page' : undefined}
      onClick={onOpen}
      className={`${SHEET_CARD} ui-focus-ring ui-press-wide flex min-h-[4.25rem] min-w-0 flex-col justify-between gap-1.5 p-3 text-left text-[15px] leading-5 text-foreground aria-[current]:ring-[1.5px] aria-[current]:ring-inset aria-[current]:ring-foreground`}
    >
      {/* First for a screen reader, though it stands below. */}
      <span className="order-1 max-w-full truncate capitalize">{label}</span>
      <span className="flex h-5 items-center justify-between gap-1 text-secondary [&_svg]:h-5 [&_svg]:w-5">
        {icon}
        {figure}
      </span>
    </button>
  );
}

const glyph = (paths: readonly string[]) => (
  <RowIcon>
    {paths.map((d) => (
      <path key={d} d={d} />
    ))}
  </RowIcon>
);

const FIGURE = 'text-[13px] leading-5 tabular-nums';

function TaskParts({ panels, job, leaveFor }: Pick<TaskSheetProps, 'panels' | 'job' | 'leaveFor'>) {
  const t = useT();
  const count = shownChangeCount(job);
  const changes = useChangeCount(typeof count === 'number' ? count : 0);
  const context = useContextSize();
  const { tab, setTab, openWorkspace } = panels;
  const workspace = (part: WorkspaceTab) => () => leaveFor(() => openWorkspace(part));
  return (
    <div className="mt-3 grid grid-cols-3 gap-2 max-[359px]:grid-cols-2 sm:grid-cols-6">
      <PartTile
        icon={glyph(TAB_GLYPHS.git)}
        label={t('jobPage.changes')}
        figure={
          count ? (
            <span className={FIGURE}>
              <span aria-hidden="true">{typeof count === 'number' ? changes.label : '–'}</span>
              <span className="sr-only">
                {typeof count === 'number' ? changes.title : t(count)}
              </span>
            </span>
          ) : null
        }
        onOpen={workspace('git')}
      />
      <PartTile icon={<FolderIcon />} label={t('jobPage.files')} onOpen={workspace('files')} />
      <PartTile
        icon={<TerminalIcon />}
        label={t('jobPage.terminal')}
        onOpen={workspace('terminal')}
      />
      <PartTile
        icon={glyph([
          'M6 7v10',
          'M11 5h9M11 12h9M11 19h9',
          'M6 7a2 2 0 1 0 0-4 2 2 0 0 0 0 4Zm0 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
        ])}
        label={t(VIEW_LABELS.trajectory)}
        current={tab === 'trajectory'}
        onOpen={() => leaveFor(() => setTab('trajectory'))}
      />
      <PartTile
        icon={glyph(['M5.6 18.5a9 9 0 1 1 12.8 0', 'm12 13 3.5-4'])}
        label={t(VIEW_LABELS.context)}
        current={tab === 'context'}
        figure={
          context ? (
            <span
              className={`${FIGURE} ${context.className} flex items-center gap-1 [&_svg]:h-3 [&_svg]:w-3`}
            >
              {context.mark}
              <span aria-hidden="true">{context.short}</span>
              <span className="sr-only">{context.name}</span>
            </span>
          ) : null
        }
        onOpen={() => leaveFor(() => setTab('context'))}
      />
      <PartTile
        icon={glyph(TAB_GLYPHS.environment)}
        label={t('environment.title')}
        onOpen={workspace('environment')}
      />
    </div>
  );
}

/** How much of the steps Chat shows, and whether the choice is this task's alone. */
function StepsShown({
  presentation,
  onPresentationChange,
}: Pick<TaskSheetProps, 'presentation' | 'onPresentationChange'>) {
  const t = useT();
  const id = useId();
  const { mode, taskOnly, defaultMode } = presentation;
  return (
    <div className="mt-4">
      <p aria-hidden="true" className="mb-1.5 px-1 text-[13px] leading-[18px] text-secondary">
        {t('transcript.displayTitle')}
      </p>
      <SegmentedControl
        kind="radio"
        name={`${id}-level`}
        layout="fill"
        label={t('transcript.displayTitle')}
        items={(['compact', 'standard', 'detailed'] as const).map((value) => ({
          value,
          label: t(`transcript.${value}`),
          title: t(`transcript.${value}Description`),
        }))}
        value={mode}
        onChange={(next) => onPresentationChange({ mode: next })}
      />
      <div className="mt-1 flex min-h-11 items-center justify-between pl-1 text-[15px] text-foreground">
        <span id={`${id}-only`}>{t('transcript.taskOnly')}</span>
        <Switch
          checked={taskOnly}
          aria-labelledby={`${id}-only`}
          aria-describedby={`${id}-only-note`}
          onChange={(next) => onPresentationChange({ taskOnly: next })}
        />
        <span id={`${id}-only-note`} hidden>
          {taskOnly
            ? t('transcript.taskOnlyOnDescription', { mode: t(`transcript.${defaultMode}`) })
            : t('transcript.taskOnlyOffDescription')}
        </span>
      </div>
    </div>
  );
}

/** What runs and what the agent has written down, while there is any. */
function RunRows({
  panels,
  job,
  run,
  stopping,
  onStop,
  activity,
  leaveFor,
}: Pick<
  TaskSheetProps,
  'panels' | 'job' | 'run' | 'stopping' | 'onStop' | 'activity' | 'leaveFor'
>) {
  const t = useT();
  const stopsBelow = useStopsBelow(job, panels.subagent !== null);
  const stops = isLiveRunState(run) && !stopsBelow;
  if (!stops && !activity.hasTodos && !activity.hasSubagents) return null;
  return (
    <SheetGroup>
      {stops ? (
        <SheetRow
          icon={<span className="h-3.5 w-3.5 rounded-[3px] bg-current" />}
          label={t(stopping ? 'jobPage.stopping' : 'jobPage.stop')}
          aria-disabled={stopping || undefined}
          onClick={stopping ? undefined : () => leaveFor(onStop)}
        />
      ) : null}
      {activity.hasTodos ? (
        <SheetRow
          icon={<ActivityIcon />}
          label={t('activityWindow.tasks')}
          detail={`${activity.todosDone}/${activity.todosTotal}`}
          opens
          onClick={() => leaveFor(() => activity.toggleActivity('todos'))}
        />
      ) : null}
      {activity.hasSubagents ? (
        <SheetRow
          icon={<BoxesIcon />}
          label={t('activityWindow.subagents')}
          detail={activity.subagentCount}
          opens
          onClick={() => leaveFor(() => activity.toggleActivity('subagents'))}
        />
      ) : null}
    </SheetGroup>
  );
}

const FORK_ICONS = {
  fork: glyph([
    'M7 8.5a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm10 0a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Zm-5 12a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5Z',
    'M7 8.5c0 4 5 3 5 7 0-4 5-3 5-7',
  ]),
  join: <PlusIcon />,
};

/** What makes another conversation of this one. */
function CopyRows({
  panels,
  forkBlocked,
  making,
  onFork,
  actions,
  leaveFor,
}: Pick<TaskSheetProps, 'panels' | 'forkBlocked' | 'making' | 'onFork' | 'actions' | 'leaveFor'>) {
  const t = useT();
  const inactive = Boolean(forkBlocked) || actions.busy;
  return (
    <SheetGroup>
      <SheetRow
        icon={glyph(['M4 5.5h16v11h-9l-4 3.5v-3.5H4v-11Z'])}
        label={t('sideChat.new')}
        onClick={() => leaveFor(() => panels.openWorkspace(panels.addSideChat()))}
      />
      {(['fork', 'join'] as const).map((kind) => {
        const pending = making === kind;
        return (
          <SheetRow
            key={kind}
            icon={pending ? <Spinner /> : FORK_ICONS[kind]}
            label={t(FORK_WORDS[kind][pending ? 'creating' : 'label'])}
            // While it is made, its name says why.
            note={forkBlocked && !pending ? t(forkBlocked) : undefined}
            aria-disabled={inactive || undefined}
            aria-busy={pending || undefined}
            onClick={inactive ? undefined : () => leaveFor(() => onFork(kind))}
          />
        );
      })}
    </SheetGroup>
  );
}

function KeepRows({
  job,
  title,
  actions: { busy, error, pinned, togglePin, downloading, downloadLog },
  onRename,
  leaveFor,
}: Pick<TaskSheetProps, 'job' | 'title' | 'actions' | 'onRename' | 'leaveFor'>) {
  const t = useT();
  const task = { ...job, title };
  return (
    <>
      <SheetGroup>
        <SheetRow
          icon={<PencilIcon />}
          label={t('taskActions.rename')}
          disabled={busy}
          onClick={() => leaveFor(onRename)}
        />
        <SheetRow
          icon={<PinIcon filled={pinned} />}
          label={t(pinned ? 'taskActions.unpin' : 'taskActions.pin')}
          aria-disabled={busy || undefined}
          onClick={busy ? undefined : togglePin}
        />
        <SheetRow
          icon={downloading ? <Spinner /> : <DownloadIcon />}
          label={t(downloading ? 'taskActions.downloadingLog' : 'taskActions.downloadLog')}
          aria-disabled={downloading || undefined}
          aria-busy={downloading || undefined}
          onClick={downloading ? undefined : downloadLog}
        />
      </SheetGroup>
      {error ? (
        <ErrorText role="alert" className="mt-2 px-1 text-[13px]">
          {error}
        </ErrorText>
      ) : null}
      {job.archivedAt || !taskList.archive || !taskList.remove ? null : (
        <SheetGroup>
          <SheetRow
            icon={<ArchiveIcon name="archive" />}
            label={t('sidebar.archiveTask')}
            onClick={() => leaveFor(() => taskList.archive?.(task))}
          />
          <SheetRow
            icon={<TrashIcon />}
            label={t('sidebar.deleteForever')}
            danger
            onClick={() => leaveFor(() => taskList.remove?.(task))}
          />
        </SheetGroup>
      )}
    </>
  );
}

/** Where the task works, and what it was made from. */
function TaskPlace({ job, status }: Pick<TaskSheetProps, 'job' | 'status'>) {
  const t = useT();
  const { repo, branch } = job;
  const place = isTemporaryWorkspace(repo)
    ? null
    : isNamedProject(repo)
      ? projectTitle(repo, t, job.projectName, job.repositories)
      : repo;
  return (
    // A link is as tall as a finger needs, over the space around it.
    <div className="flex min-w-0 flex-col items-start gap-1 text-[13px] leading-[18px] text-secondary [&_a]:relative [&_a]:inline-block [&_a]:py-[13px]">
      {status ? <div className="flex w-full">{status}</div> : null}
      {place ? (
        <span className="max-w-full break-words">{branch ? `${place} · ${branch}` : place}</span>
      ) : null}
      <ForkedFrom source={job.forkedFrom} className="max-w-full" />
      <SharedWorkspaceBadge sandboxId={job.sandboxId} />
      {job.archivedAt ? (
        <Link href="/archived" className="ui-focus-ring rounded-sm ui-link">
          {t('sessionArchive.back')}
        </Link>
      ) : null}
    </div>
  );
}

/** What a phone's task page can show and do, which a wider window has in its header. */
export function TaskSheet(props: TaskSheetProps) {
  const { panels, job, title, status, returnFocus, onClose } = props;
  const t = useT();
  return (
    <DialogFrame
      sheet
      ground="cards"
      title={title}
      description={<TaskPlace job={job} status={status} />}
      returnFocus={returnFocus}
      closeLabel={t('taskActions.close')}
      onClose={onClose}
    >
      <TaskParts {...props} />
      {panels.tab === 'chat' ? <StepsShown {...props} /> : null}
      <RunRows {...props} />
      <CopyRows {...props} />
      <KeepRows {...props} />
    </DialogFrame>
  );
}
