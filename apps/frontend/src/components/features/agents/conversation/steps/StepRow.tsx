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
import { useRowDisclosure } from './rowDisclosure';
import { StepEvidence } from './StepEvidence';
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

/**
 * The icon, the title, the result and the time in one line. On a phone the result takes a second
 * line, under the title.
 */
const HEADER =
  'grid min-h-9 grid-cols-[1rem_minmax(0,1fr)_auto] items-center gap-x-2.5 py-1 text-left text-[14px] leading-5 sm:grid-cols-[1rem_fit-content(65%)_minmax(0,1fr)_auto] [@media(pointer:coarse)]:min-h-11';
const RESULT = 'col-start-2 row-start-2 min-w-0 truncate sm:col-start-3 sm:row-start-1';

function StepMark({ reading: { running, failed, icon } }: { reading: StepReading }) {
  const t = useT();
  return (
    <span className="flex h-5 w-4 items-center justify-center">
      {running ? (
        <span
          aria-hidden="true"
          data-running=""
          className="ui-pulse h-2 w-2 rounded-full bg-blue-500 motion-reduce:animate-none"
        />
      ) : failed ? (
        <OutcomeMark outcome="failed" label={t('transcript.callFailed')} />
      ) : (
        <ToolIcon kind={icon} />
      )}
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
      className={`${RESULT} text-secondary`}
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
  if (!reading.result) return null;
  return (
    <span
      data-step-result=""
      title={reading.result}
      className={`${RESULT} ${reading.failed ? 'text-rose-700 dark:text-rose-400' : 'text-secondary'}`}
    >
      {reading.result}
    </span>
  );
}

const TIME =
  'col-start-3 row-start-1 whitespace-nowrap text-[13px] tabular-nums text-muted sm:col-start-4';

/** A running call's clock, or the time a call took when that was a second or more. */
function StepTime({ reading, startedAt }: { reading: StepReading; startedAt?: string }) {
  if (reading.running) {
    return (
      <span aria-hidden="true" className={TIME}>
        <ActivityTimer startedAt={startedAt} />
      </span>
    );
  }
  const { durationMs } = reading;
  if (durationMs === undefined || durationMs < 1000) return null;
  return <span className={TIME}>{formatDuration(durationMs)}</span>;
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
  // Without a result to its right, a title may take its room.
  const alone = !reading.running && !reading.result;
  return (
    <div data-block-key={row.anchors[0]} className="relative min-w-0">
      {row.anchors.slice(1).map((anchor) => (
        <span
          key={anchor}
          data-block-key={anchor}
          aria-hidden="true"
          className="pointer-events-none absolute inset-0"
        />
      ))}
      <div className="-mx-2 flex items-center gap-1">
        <button
          type="button"
          aria-expanded={open}
          aria-controls={id}
          title={
            starter
              ? `${reading.summary} · ${t('step.delegatedBy', { id: starter })}`
              : reading.summary
          }
          onClick={() => setOpen(!open)}
          className={`ui-focus-ring ui-press-wide min-w-0 flex-1 rounded-md px-2 hover:bg-surface-hover ${HEADER}`}
        >
          <StepMark reading={reading} />
          <span
            className={`min-w-0 truncate font-medium text-foreground ${alone ? 'sm:col-span-2' : ''}`}
          >
            {reading.title}
          </span>
          {starter ? (
            <>
              {' '}
              <span className="sr-only">{t('step.subagentTool')}</span>{' '}
            </>
          ) : null}
          <StepOutcome reading={reading} tool={liveTool} />
          <StepTime key={startedAt} reading={reading} startedAt={startedAt} />
        </button>
        {actions ? <div className="shrink-0 pr-2">{actions}</div> : null}
      </div>
      <div
        id={id}
        hidden={!open}
        role="group"
        aria-label={t('step.evidence', { title: reading.title })}
        className={`mb-3.5 mt-0.5 rounded-lg bg-surface-muted sm:ml-[26px] ${arrive ? 'ui-arrive' : ''}`}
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
