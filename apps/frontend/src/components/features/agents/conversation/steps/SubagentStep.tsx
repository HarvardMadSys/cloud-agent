'use client';

// A call that started a subagent, as one row like any other step. Its instructions, what it
// returned and its own calls open beneath the row.

import { Fragment, memo, useId, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import type { Translator } from '@/lib/i18n/translate';
import { useNow } from '@/lib/useNow';
import type { LiveTool } from '../../trajectory/agentLiveStatus';
import { runClock } from '../../runState';
import type { ToolUseEvent } from '../../types';
import { ToolIcon } from '../activityIcons';
import { subagentReturn } from '../activityOverview';
import { ActivityTimer } from '../LiveAgentStatus';
import { OverlaidAnchors } from '../StatusRows';
import { SubagentSwitch } from '../SubagentSwitch';
import {
  DelegationReplyDetails,
  ToolActivityDetails,
  activityTitle,
  statusLabel,
} from '../ToolActivityDetails';
import {
  parseToolActivity,
  recordedAgentStates,
  recordedAgentTargets,
  type DelegationReply,
  type ToolActivity,
} from '../toolActivity';
import { callDuration, callFailed, toolResultLabel } from '../callOutcome';
import { toolSummary } from '../toolSummary';
import { useRowDisclosure } from './rowDisclosure';
import { endedByItself, failedSteps, recordedStatus } from './rowOutcome';
import { TrajectoryLink } from './StepEvidence';
import {
  EVIDENCE_GROUND,
  EVIDENCE_PLACE,
  FAILED_INK,
  RunningDot,
  STEP_RESULT,
  StepHeader,
} from './StepHeader';
import { readStep } from './stepReading';
import { StepRow, type StepRowProps } from './StepRow';
import type { SubagentChatRow } from './types';

export type SubagentStepProps = Omit<StepRowProps, 'row' | 'actions'> & { row: SubagentChatRow };

type Delegation = Extract<ToolActivity, { kind: 'delegation' }>;

function delegationOf(event: ToolUseEvent): Delegation | undefined {
  const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
  return activity?.kind === 'delegation' ? activity : undefined;
}

/**
 * What the subagent returned. Only Claude Code's and OpenCode's calls record it as their result:
 * a failed Codex start has an error there, and Codex's answers come with the agent's state.
 */
function returnedBy({ call: { event }, agent }: SubagentChatRow): DelegationReply | undefined {
  const reply = agent?.reply;
  if (reply?.state !== 'failed' || reply.text) return reply;
  const text = event.output?.join('\n').trim();
  return text ? { ...reply, text } : reply;
}

function firstLine(text: string | undefined): string | undefined {
  return text
    ?.split('\n')
    .map((line) => line.trim())
    .find(Boolean);
}

interface SubagentReading {
  title: string;
  agentType?: string;
  status?: string;
  failed: boolean;
  /** Why it failed, on one line. */
  reason?: string;
  running: boolean;
  duration: string | null;
}

function readSubagent(row: SubagentChatRow, t: Translator): SubagentReading {
  const { event } = row.call;
  const delegation = delegationOf(event);
  const status = recordedStatus(row);
  const failed = failedSteps(row) > 0;
  const reply = row.agent?.reply;
  return {
    title:
      delegation?.description ??
      (delegation ? activityTitle(t, delegation.title) : toolSummary(event)),
    agentType: delegation?.agentType,
    status,
    failed,
    reason: failed
      ? firstLine(returnedBy(row)?.text ?? (row.agent && subagentReturn(row.agent)?.text))
      : undefined,
    // A call still waited for is certain to run; a recorded "running" may be long past.
    running: !failed && calledEvents(row).some((call) => call.resultState === 'waiting'),
    // The start of a background or Codex subagent ends at once, so its time is not the subagent's.
    duration: reply && reply.state !== 'background' ? callDuration(event) : null,
  };
}

/** The seconds since the call that is still waited for was recorded. */
function RunningClock({ since }: { since: number }) {
  const now = useNow(true);
  return (
    <span role="timer" aria-live="off">
      {runClock(now - since)}
    </span>
  );
}

function rowTime(event: ToolUseEvent, duration: string | null): ReactNode {
  const since = event.resultState === 'waiting' ? Date.parse(event.at ?? '') : NaN;
  return Number.isFinite(since) ? <RunningClock since={since} /> : duration;
}

function RowMark({ failed, running }: { failed: boolean; running: boolean }) {
  if (running) return <RunningDot className="bg-violet-600 dark:bg-violet-400" />;
  return (
    <ToolIcon
      kind="subagent"
      className={failed ? FAILED_INK : 'text-violet-600 dark:text-violet-400'}
    />
  );
}

/**
 * The call the subagent waits for, while its row is closed over it and the call that started it is
 * waited for too. One that runs on in the background stays as it was recorded.
 */
function callUnder({ call, steps }: SubagentChatRow, live?: LiveTool): ToolUseEvent | undefined {
  if (call.event.resultState !== 'waiting') return undefined;
  const waiting = steps
    .flatMap((step) => step.calls)
    .map(({ event }) => event)
    .filter((event) => event.resultState === 'waiting');
  return waiting.find((event) => isLive(event, live)) ?? waiting.at(-1);
}

function RunningCall({ event }: { event: ToolUseEvent }) {
  const { title } = readStep([event], useT());
  return (
    <>
      <span title={title} className="min-w-0 truncate">
        {title}
      </span>{' '}
      <span aria-hidden="true" className="shrink-0 tabular-nums">
        · <ActivityTimer key={event.id ?? event.sourceEventId} startedAt={event.at ?? undefined} />
      </span>
    </>
  );
}

/**
 * How the subagent stands: its recorded state, or else how its call ended. That a result came says
 * nothing of the subagent.
 */
function outcomeWords(
  { call: { event }, agent }: SubagentChatRow,
  status: string | undefined,
  t: Translator,
) {
  if (status) return statusLabel(t, status);
  if (!endedByItself(event) && agent?.reply?.state === 'background') {
    return t('subagentStep.background');
  }
  return event.resultState === 'received' ? undefined : toolResultLabel(event, t);
}

/**
 * Its type, its calls and how it stands, as one line of words like any other step's result. Of a
 * running call the name gives way before its clock does.
 */
function RowResult({
  row,
  reading,
  running,
}: {
  row: SubagentChatRow;
  reading: SubagentReading;
  /** The subagent's own running call, where only this row can say it. */
  running?: ToolUseEvent;
}) {
  const t = useT();
  const { agentType, status, failed, reason } = reading;
  const count = row.steps.reduce((sum, step) => sum + step.calls.length, 0);
  const calls = count
    ? t(count === 1 ? 'subagent.calls.one' : 'subagent.calls.other', { count })
    : undefined;
  const ink = failed ? FAILED_INK : undefined;
  const parts = [
    { words: agentType },
    { words: calls },
    { words: running ? undefined : outcomeWords(row, status, t), ink },
    { words: reason, ink },
  ].filter(({ words }) => words);
  const words = parts.map(({ words: said, ink: own }, index) => (
    <Fragment key={index}>
      {index ? <span aria-hidden="true"> · </span> : null}
      <span className={own}>{said}</span>{' '}
    </Fragment>
  ));
  if (running) {
    return (
      // Its clock keeps away from the subagent's own, at the row's end.
      <span className={`${STEP_RESULT} flex gap-1 text-muted [@container(min-width:32rem)]:pr-6`}>
        {parts.length ? (
          <>
            <span className="max-w-[60%] shrink-0 truncate">{words}</span>
            <span aria-hidden="true">·</span>
          </>
        ) : null}
        <RunningCall event={running} />
      </span>
    );
  }
  return (
    <span
      title={parts.map(({ words: said }) => said).join(' · ')}
      className={`${STEP_RESULT} truncate text-muted`}
    >
      {words}
    </span>
  );
}

/**
 * The starting call as it was given, with every agent and state recorded for it since. The row
 * says its description, which is left out here.
 */
function launchDetails({ call: { event }, agent }: SubagentChatRow): Delegation | undefined {
  const own = delegationOf(event) ?? agent?.activity;
  if (!own) return undefined;
  const answered = !callFailed(event) && event.resultState !== 'cancelled';
  const output = answered ? event.output?.join('\n') : undefined;
  const states = new Map(
    [...own.states, ...recordedAgentStates(output), ...(agent?.activity.states ?? [])].map(
      (state) => [state.id, state],
    ),
  );
  return {
    ...own,
    description: undefined,
    model: own.model ?? agent?.activity.model,
    targets: [
      ...new Set([
        ...own.targets,
        ...recordedAgentTargets(output),
        ...(agent?.activity.targets ?? []),
      ]),
    ],
    states: [...states.values()],
  };
}

function SubagentEvidence({
  row,
  openByDefault,
  jobId,
  onInspectEvent,
  liveTool,
}: SubagentStepProps) {
  const t = useT();
  const { event } = row.call;
  const activity = launchDetails(row);
  const reply = returnedBy(row);
  return (
    <>
      <div className={`group/call relative ${EVIDENCE_GROUND}`}>
        <div className="space-y-2 px-3.5 py-2.5">
          {activity ? <ToolActivityDetails activity={activity} /> : null}
          {reply ? <DelegationReplyDetails reply={reply} showStatus={false} /> : null}
        </div>
        {onInspectEvent ? <TrajectoryLink onOpen={() => onInspectEvent(event, jobId)} /> : null}
      </div>
      {row.steps.length ? (
        <div
          role="group"
          aria-label={t('transcript.calls')}
          className="ml-1 mt-2 min-w-0 border-l border-violet-200 pl-4 dark:border-violet-500/30"
        >
          {row.steps.map((step) => (
            <StepRow
              key={step.key}
              row={step}
              nested
              liveTool={
                step.calls.some((call) => isLive(call.event, liveTool)) ? liveTool : undefined
              }
              {...{ openByDefault, jobId, onInspectEvent }}
            />
          ))}
        </div>
      ) : null}
    </>
  );
}

function isLive(event: ToolUseEvent, live: LiveTool | undefined): boolean {
  if (!live) return false;
  return event.id === undefined
    ? event.sourceEventId !== undefined && event.sourceEventId === live.call.sourceEventId
    : event.id === live.call.id;
}

/**
 * The row's reading anchors after its own. The calls beneath it draw theirs while it is open, so
 * each is on the page once.
 */
function overlaidAnchors({ anchors, steps }: SubagentChatRow, open: boolean): string[] {
  const nested = new Set(steps.flatMap((step) => step.anchors));
  const own = anchors.slice(1).filter((anchor) => !nested.has(anchor));
  return open ? own : [...own, ...nested];
}

function SubagentStepView(props: SubagentStepProps) {
  const { row, openByDefault, jobId, liveTool } = props;
  const t = useT();
  const bodyId = useId();
  const { open, setOpen, arrive } = useRowDisclosure(row.key, openByDefault);
  const { event } = row.call;
  const reading = readSubagent(row, t);
  const { title } = reading;
  return (
    <div role="group" aria-label={t('subagent.region', { title })} className="min-w-0">
      <div data-block-key={row.anchors[0]} className="relative min-w-0">
        <OverlaidAnchors anchors={overlaidAnchors(row, open)} />
        <StepHeader
          open={open}
          controls={bodyId}
          onToggle={() => setOpen(!open)}
          tooltip={`${toolSummary(event)} · ${toolResultLabel(event, t)}`}
          mark={<RowMark failed={reading.failed} running={reading.running} />}
          title={title}
          result={
            <>
              {' '}
              <RowResult
                row={row}
                reading={reading}
                running={open ? undefined : callUnder(row, liveTool)}
              />{' '}
            </>
          }
          time={rowTime(event, reading.duration)}
          actions={
            <SwitchTarget>
              <SubagentSwitch event={event} jobId={jobId} compact />
            </SwitchTarget>
          }
        />
      </div>
      <div
        id={bodyId}
        role="group"
        aria-label={t('step.evidence', { title })}
        hidden={!open}
        className={`${EVIDENCE_PLACE} ${arrive ? 'ui-arrive' : ''}`}
      >
        {open ? <SubagentEvidence {...props} /> : null}
      </div>
    </div>
  );
}

/** Gives the switch a finger's width on a touch screen, and takes no room when there is none. */
function SwitchTarget({ children }: { children: ReactNode }) {
  return (
    <span className="flex shrink-0 pr-1.5 empty:hidden [&>button]:min-h-8 [&>button]:min-w-8 [&>button]:justify-center [@media(pointer:coarse)]:[&>button]:min-h-11 [@media(pointer:coarse)]:[&>button]:min-w-11">
      {children}
    </span>
  );
}

/** The overview is built anew for each streamed event, so a subagent is compared by its record. */
function sameAgent(left: SubagentChatRow['agent'], right: SubagentChatRow['agent']): boolean {
  if (left === right) return true;
  if (!left || !right) return false;
  return (
    JSON.stringify([left.activity, left.reply]) === JSON.stringify([right.activity, right.reply])
  );
}

function calledEvents(row: SubagentChatRow): ToolUseEvent[] {
  return [row.call, ...row.steps.flatMap((step) => step.calls)].map((call) => call.event);
}

function sameItems(left: readonly unknown[], right: readonly unknown[]): boolean {
  return left.length === right.length && left.every((item, index) => item === right[index]);
}

function sameRow(left: SubagentChatRow, right: SubagentChatRow): boolean {
  if (left === right) return true;
  return (
    left.key === right.key &&
    sameItems(left.anchors, right.anchors) &&
    sameItems(
      left.steps.flatMap((step) => [step.key, ...step.anchors]),
      right.steps.flatMap((step) => [step.key, ...step.anchors]),
    ) &&
    sameItems(calledEvents(left), calledEvents(right)) &&
    sameAgent(left.agent, right.agent)
  );
}

// A running turn draws its rows for every streamed event.
export const SubagentStep = memo(
  SubagentStepView,
  (previous, next) =>
    previous.openByDefault === next.openByDefault &&
    previous.jobId === next.jobId &&
    previous.onInspectEvent === next.onInspectEvent &&
    previous.liveTool === next.liveTool &&
    sameRow(previous.row, next.row),
);
