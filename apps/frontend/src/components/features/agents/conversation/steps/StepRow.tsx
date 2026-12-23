'use client';

// One step as one row: what it did, how it came out and how long it took. Its evidence opens under
// it, and is drawn only while open.

import { memo, useId, useMemo, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { formatDuration } from '@/lib/metricFormat';
import type { LiveTool } from '../../trajectory/agentLiveStatus';
import { OutcomeMark, ToolIcon } from '../activityIcons';
import { drawsSame } from '../drawsSame';
import { usePaced } from '../LatestOutputLine';
import { latestOutputLines } from '../latestOutputLines';
import { ActivityTimer } from '../LiveAgentStatus';
import { OverlaidAnchors } from '../StatusRows';
import { useRowDisclosure } from './rowDisclosure';
import { StepEvidence } from './StepEvidence';
import {
  EVIDENCE_GROUND,
  EVIDENCE_PLACE,
  FAILED_INK,
  RunningDot,
  STEP_RESULT,
  StepHeader,
} from './StepHeader';
import { readStep, type StepReading } from './stepReading';
import type { InspectEvent, StepChatRow } from './types';

export interface StepRowProps {
  row: StepChatRow;
  /** Open unless the reader closed it: the Detailed level. */
  openByDefault: boolean;
  jobId: string;
  onInspectEvent?: InspectEvent;
  /** The running call, when it is this row's. */
  liveTool?: LiveTool;
  /** Drawn after the row's own words, outside its toggle. */
  actions?: ReactNode;
  /** Drawn under the call that started its subagent. Elsewhere such a call says whose it is. */
  nested?: boolean;
}

function StepMark({ reading: { running, failed, icon } }: { reading: StepReading }) {
  const t = useT();
  if (running) return <RunningDot />;
  if (!failed) return <ToolIcon kind={icon} />;
  return (
    // As large as the icon it takes the place of.
    <span className="flex [&_svg]:h-4 [&_svg]:w-4">
      <OutcomeMark outcome="failed" label={t('transcript.callFailed')} />
    </span>
  );
}

/**
 * The latest line a running call has printed, else that it runs. Always one line, so output moves
 * nothing; it changes too often to be read out.
 */
function RunningResult({ tool }: { tool?: LiveTool }) {
  const t = useT();
  const output = usePaced(tool?.output);
  const lines = useMemo(() => latestOutputLines(output ?? ''), [output]);
  const line = tool?.outputCut ? t('liveStatus.outputLater') : lines.at(-1)?.trim();
  return (
    <span
      data-step-result=""
      title={lines.join('\n') || undefined}
      className={`${STEP_RESULT} truncate text-muted`}
    >
      {line ? (
        <>
          <span className="sr-only">{t('step.running')}</span>
          <span aria-hidden="true">{line}</span>
        </>
      ) : (
        t('step.running')
      )}
    </span>
  );
}

function StepOutcome({ reading, tool }: { reading: StepReading; tool?: LiveTool }) {
  if (reading.running) return <RunningResult key={tool?.call.id} tool={tool} />;
  return (
    <span
      data-step-result=""
      title={reading.result}
      className={`${STEP_RESULT} truncate ${reading.failed ? FAILED_INK : 'text-muted'}`}
    >
      {reading.result}
    </span>
  );
}

/** A running call's clock, or the time a call took when that was a second or more. */
function stepTime({ running, durationMs }: StepReading, startedAt?: string): ReactNode {
  if (running) {
    return (
      <span aria-hidden="true">
        <ActivityTimer key={startedAt} startedAt={startedAt} />
      </span>
    );
  }
  return durationMs === undefined || durationMs < 1000 ? null : formatDuration(durationMs);
}

function StepRowView({
  row,
  openByDefault,
  jobId,
  onInspectEvent,
  liveTool,
  actions,
  nested = false,
}: StepRowProps) {
  const t = useT();
  const id = useId();
  const { open, setOpen, arrive } = useRowDisclosure(row.key, openByDefault);
  const events = row.calls.map(({ event }) => event);
  const reading = readStep(events, t);
  const running = events.findLast((event) => event.resultState === 'waiting');
  const startedAt = liveTool?.call.at ?? running?.at ?? undefined;
  const starter = nested ? undefined : events[0].parentToolUseId;
  return (
    <div data-block-key={row.anchors[0]} className="relative min-w-0">
      <OverlaidAnchors anchors={row.anchors.slice(1)} />
      <StepHeader
        open={open}
        controls={id}
        onToggle={() => setOpen(!open)}
        tooltip={
          starter
            ? `${reading.summary} · ${t('step.delegatedBy', { id: starter })}`
            : reading.summary
        }
        mark={<StepMark reading={reading} />}
        title={reading.title}
        note={starter ? t('step.subagentTool') : undefined}
        result={
          reading.running || reading.result ? (
            <StepOutcome reading={reading} tool={liveTool} />
          ) : null
        }
        time={stepTime(reading, startedAt)}
        actions={actions ? <div className="shrink-0 pr-2.5">{actions}</div> : null}
      />
      <div
        id={id}
        hidden={!open}
        role="group"
        aria-label={t('step.evidence', { title: reading.title })}
        className={`${EVIDENCE_PLACE} ${EVIDENCE_GROUND} ${arrive ? 'ui-arrive' : ''}`}
      >
        {open ? (
          <StepEvidence
            calls={row.calls}
            rowKey={row.key}
            title={reading.title}
            {...{ jobId, onInspectEvent }}
          />
        ) : null}
      </div>
    </div>
  );
}

function sameRow(one: StepChatRow, other: StepChatRow): boolean {
  return (
    one === other ||
    (one.key === other.key &&
      one.anchors.length === other.anchors.length &&
      one.anchors.every((anchor, index) => anchor === other.anchors[index]) &&
      one.calls.length === other.calls.length &&
      one.calls.every(
        ({ event, blockKey }, index) =>
          event === other.calls[index].event && blockKey === other.calls[index].blockKey,
      ))
  );
}

// A running turn builds its rows anew for every streamed event, and most are as they were.
export const StepRow = memo(
  StepRowView,
  (previous, next) =>
    previous.openByDefault === next.openByDefault &&
    previous.jobId === next.jobId &&
    previous.onInspectEvent === next.onInspectEvent &&
    previous.liveTool === next.liveTool &&
    previous.nested === next.nested &&
    sameRow(previous.row, next.row) &&
    drawsSame(previous.actions, next.actions),
);
