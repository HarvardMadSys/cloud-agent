'use client';

import type { ReactNode } from 'react';
import { useT } from '@/components/providers';
import { CrossfadeLabel } from '@/components/ui/CrossfadeLabel';
import { StatusGlyph, type StatusMark } from '@/components/ui/StatusGlyph';
import { isTemporaryWorkspace } from '@/lib/temporaryWorkspace';
import { RUN_STATE_LABELS, type RunState } from '../runState';
import { projectLabel } from '../sidebar/conversations';
import type { AgentJob } from '../types';
import { ContextWarning } from './ContextMeter';
import type { NEXT_TURN } from './JobDetailHeader';
import { useRunStatus } from './useRunStatus';

/** The mark of each state, in the one family of the task list. */
const RUN_MARKS: Record<RunState, StatusMark> = {
  queued: 'queued',
  settingUp: 'running',
  signInWait: 'needsYou',
  starting: 'running',
  awaitingFirst: 'running',
  thinking: 'running',
  retrying: 'running',
  runningTool: 'running',
  answerWait: 'needsYou',
  finishing: 'running',
  stopping: 'running',
  done: 'done',
  stopped: 'stopped',
  signIn: 'needsYou',
  failed: 'failed',
};

/** The state as its mark alone, for a line with something else to say. */
export function RunMark({ run }: { run: RunState }) {
  const t = useT();
  return (
    <>
      <StatusGlyph mark={RUN_MARKS[run]} />
      <span className="sr-only">{t(RUN_STATE_LABELS[run])}</span>
    </>
  );
}

function Part({ first = false, children }: { first?: boolean; children: ReactNode }) {
  return (
    <span className="flex shrink-0 items-center gap-1">
      {first ? null : <span aria-hidden="true">·</span>}
      {children}
    </span>
  );
}

/**
 * The state of the shown turn's run and its time, then what there is room for: a part that does not
 * fit goes to a second line, which is cut off.
 */
export function RunLine({
  job,
  turn,
  run: state,
  seenAt,
}: {
  job: AgentJob;
  turn: AgentJob | typeof NEXT_TURN;
  run: RunState;
  seenAt: number;
}) {
  const t = useT();
  const { run, live, label, shownClock } = useRunStatus(turn, state, seenAt);
  return (
    <div
      role="group"
      aria-label={t('runState.region')}
      data-live={live}
      className="flex h-[18px] min-w-0 flex-1 flex-wrap items-center gap-x-1 overflow-hidden"
    >
      <Part first>
        <StatusGlyph mark={RUN_MARKS[run]} />
        <CrossfadeLabel id={run}>{label}</CrossfadeLabel>
      </Part>
      {shownClock ? (
        <Part>
          <span className="tabular-nums">{shownClock}</span>
        </Part>
      ) : null}
      <ContextWarning />
      {job.archivedAt ? <Part>{t('sessionArchive.badge')}</Part> : null}
      {isTemporaryWorkspace(job.repo) ? null : (
        <span className="flex min-w-0 flex-1 basis-16 items-center gap-1">
          <span aria-hidden="true">·</span>
          <span className="truncate">{projectLabel(job.repo, t, job.projectName)}</span>
        </span>
      )}
    </div>
  );
}
