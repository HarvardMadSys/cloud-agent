'use client';

// What an open step shows under its row: what the call was given and what came of it, each cut to
// the lines a reviewer reads first. The rest opens in place, and the whole record in Trajectory.

import { memo, useId, useMemo, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import type { ToolUseEvent } from '../../types';
import { latestOutputLines } from '../latestOutputLines';
import { isStopNotice } from '../stopNotice';
import { DelegationReplyDetails, ToolActivityDetails } from '../ToolActivityDetails';
import { parseToolActivity, recordedDelegationReply, type ToolActivity } from '../toolActivity';
import { callFailed, toolResultLabel } from '../callOutcome';
import {
  changeDiff,
  lastLines,
  lineRangeText,
  readToolCall,
  recordedExitCode,
  type ToolCallReading,
} from '../toolCallReading';
import { InlineDiff } from '../ToolCallReadingView';
import { shellCommand } from '../toolSummary';
import { callOutput, statedExitCode, storedOutputNote } from './outputReading';
import { QuestionEvidence } from './QuestionEvidence';
import { askedQuestions } from './questionReading';
import { useRowDisclosure } from './rowDisclosure';
import {
  DIFF_LINES,
  FAILED_OUTPUT_LINES,
  OUTPUT_LINES,
  type InspectEvent,
  type StepCall,
} from './types';

type Reading<K extends ToolCallReading['kind']> = Extract<ToolCallReading, { kind: K }>;

const TEXT_BUTTON =
  'ui-focus-ring inline-flex min-h-7 items-center rounded font-sans text-[12px] font-medium text-muted transition-colors hover:text-foreground [@media(pointer:coarse)]:min-h-11';
/**
 * Over the block's last line, so it is drawn while the pointer or the focus is on the block. A
 * touch screen always draws it: beside the last fold's toggle, or else on a line of its own.
 */
const TRAJECTORY_PLACE =
  'absolute bottom-0.5 right-2 bg-surface px-1.5 opacity-0 transition-opacity focus-visible:opacity-100 group-hover/call:opacity-100 [@media(hover:none)]:opacity-100 [@media(pointer:coarse)]:static [@media(pointer:coarse)]:-mt-2 [@media(pointer:coarse)]:ml-2 [@media(pointer:coarse)]:opacity-100 [@media(pointer:coarse)]:group-has-[[data-fold]:last-child]/call:absolute [@media(pointer:coarse)]:group-has-[[data-fold]:last-child]/call:bottom-0.5 [@media(pointer:coarse)]:group-has-[[data-fold]:last-child]/call:m-0';

/** Opens the call in Trajectory, from the corner of its evidence. */
export function TrajectoryLink({ name, onOpen }: { name?: string; onOpen: () => void }) {
  const t = useT();
  return (
    <button
      type="button"
      onClick={onOpen}
      aria-label={name && t('step.inTrajectoryOf', { title: name })}
      className={`${TEXT_BUTTON} ${TRAJECTORY_PLACE}`}
    >
      {t('step.inTrajectory')}
    </button>
  );
}

/** Lines of evidence follow each other closely, with room at the block's ends and over a fold. */
const LINES = 'px-3.5 pb-1 pt-0.5 first:pt-2.5 last:pb-2.5 has-[+[data-fold]]:pb-2.5';

function Note({ children }: { children: ReactNode }) {
  return <p className={`text-[12px] text-muted ${LINES}`}>{children}</p>;
}

function FoldToggle({
  open,
  controls,
  onToggle,
  children,
}: {
  open: boolean;
  controls: string;
  onToggle: (open: boolean) => void;
  /** Its words while closed. */
  children: ReactNode;
}) {
  const t = useT();
  return (
    <div data-fold="" className="border-border px-3.5 last:border-t last:py-0.5">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={controls}
        onClick={() => onToggle(!open)}
        className={TEXT_BUTTON}
      >
        {open ? t('step.showLess') : children}
      </button>
    </div>
  );
}

/** Whether `total` lines are cut to `limit`. Hiding one saves no more than its toggle takes. */
const folds = (total: number, limit: number) => total > limit + 1;

/** A text's first lines, or with `fromEnd` its last, and a toggle for the rest. */
function FoldedText({
  text,
  limit,
  label,
  foldKey,
  fromEnd = false,
  whole = true,
  prompt = false,
  tone = 'text-muted',
  children,
}: {
  text: string;
  limit: number;
  /** What the text is, for assistive technology. */
  label: string;
  /** What the reader's choice is remembered under. */
  foldKey: string;
  fromEnd?: boolean;
  /** False for the part of a text that is recorded. */
  whole?: boolean;
  /** Draws a `$` before the text. */
  prompt?: boolean;
  tone?: string;
  /** Said of the text, before the toggle. */
  children?: ReactNode;
}) {
  const t = useT();
  const id = useId();
  const { open, setOpen } = useRowDisclosure(foldKey, false);
  const lines = useMemo(() => lastLines(text, Infinity).lines, [text]);
  const foldable = folds(lines.length, limit);
  const shown = open || !foldable ? lines : fromEnd ? lines.slice(-limit) : lines.slice(0, limit);
  return (
    <>
      <pre
        id={id}
        role="group"
        aria-label={label}
        // Only a text opened in full is long enough to scroll.
        tabIndex={foldable && open ? 0 : undefined}
        className={`ui-focus-ring max-h-[28rem] overflow-auto whitespace-pre-wrap font-mono text-[12px] leading-relaxed [overflow-wrap:anywhere] ${LINES} ${tone}`}
      >
        {prompt ? (
          <span aria-hidden="true" className="select-none text-muted">
            ${' '}
          </span>
        ) : null}
        {shown.join('\n')}
      </pre>
      {children}
      {foldable ? (
        <FoldToggle open={open} controls={id} onToggle={setOpen}>
          {fromEnd
            ? t('step.showEarlier', { count: lines.length - limit })
            : t(whole ? 'step.showAllLines' : 'step.showStoredLines', { count: lines.length })}
        </FoldToggle>
      ) : null}
    </>
  );
}

interface ShownOutput {
  text: string;
  /** False when the record holds only a part: which lines were printed last is then not known. */
  whole: boolean;
  exitCode: number | null;
}

/** What the call returned, as a terminal shows it, with its exit code apart. */
function shownOutput(event: ToolUseEvent): ShownOutput {
  const output = callOutput(event);
  const text = storedOutputNote(event) ?? output?.text ?? '';
  const lines = latestOutputLines(text, Infinity);
  const stated = output && callFailed(event) ? statedExitCode(output) : null;
  return {
    text: (stated === null ? lines : lines.slice(0, -1)).join('\n'),
    whole: output?.whole ?? true,
    exitCode: callFailed(event)
      ? (recordedExitCode(event.exitCode, event.output?.[0], event.outputIsError) ?? stated)
      : null,
  };
}

/** A call stopped before it returned anything: a stop's notice to the agent is no output. */
function stoppedWithoutOutput(event: ToolUseEvent): boolean {
  if (isStopNotice(event.resultState, event.outputIsError)) return true;
  return (
    event.output === undefined &&
    (event.stoppedByOwner === true || event.resultState === 'cancelled')
  );
}

function StepResult({
  event,
  foldKey,
  fromEnd = false,
}: {
  event: ToolUseEvent;
  foldKey: string;
  fromEnd?: boolean;
}) {
  const t = useT();
  const { text, whole, exitCode } = useMemo(() => shownOutput(event), [event]);
  if (stoppedWithoutOutput(event)) return <Note>{t('transcript.noOutputBeforeStop')}</Note>;
  if (event.output === undefined) {
    return (
      <Note>
        {event.resultState === 'waiting'
          ? t('transcript.waitingResult')
          : toolResultLabel(event, t)}
      </Note>
    );
  }
  const about = (
    <>
      {whole ? null : (
        <p role="note" className={`text-[12px] text-status-warning ${LINES}`}>
          {t('step.outputCut')}
        </p>
      )}
      {exitCode === null ? null : (
        <p className={`font-mono text-[12px] text-muted ${LINES}`}>
          {t('toolCall.exitCode', { code: exitCode })}
        </p>
      )}
    </>
  );
  if (!text.trim()) {
    return (
      <>
        <Note>{t('transcript.noOutputText')}</Note>
        {about}
      </>
    );
  }
  return (
    <FoldedText
      text={text}
      limit={callFailed(event) ? FAILED_OUTPUT_LINES : OUTPUT_LINES}
      label={t('transcript.result')}
      foldKey={`${foldKey}:result`}
      fromEnd={fromEnd && whole}
      whole={whole}
    >
      {about}
    </FoldedText>
  );
}

interface CallProps {
  event: ToolUseEvent;
  foldKey: string;
}

function CommandEvidence({ event, foldKey, reading }: CallProps & { reading: Reading<'command'> }) {
  const t = useT();
  return (
    <>
      <FoldedText
        text={shellCommand(reading.command)}
        limit={OUTPUT_LINES}
        label={t('toolCall.command')}
        foldKey={`${foldKey}:command`}
        prompt
        tone="text-foreground"
      />
      <StepResult event={event} foldKey={foldKey} fromEnd />
    </>
  );
}

function ChangeEvidence({ event, foldKey, reading }: CallProps & { reading: Reading<'change'> }) {
  const t = useT();
  const id = useId();
  const { open, setOpen } = useRowDisclosure(`${foldKey}:diff`, false);
  const { lines } = changeDiff(reading);
  const foldable = folds(lines.length, DIFF_LINES);
  // The result of an edit that went through only says that it did.
  const plain =
    !callFailed(event) &&
    (event.resultState ? event.resultState === 'received' : event.output !== undefined);
  return (
    <>
      {lines.length ? (
        <InlineDiff
          reading={reading}
          limit={foldable && !open ? DIFF_LINES : lines.length}
          id={id}
        />
      ) : (
        <Note>{t('toolCall.noLines')}</Note>
      )}
      {foldable ? (
        <FoldToggle open={open} controls={id} onToggle={setOpen}>
          {t('step.showAllLines', {
            count: lines.filter((line) => line.marker !== 'hunk').length,
          })}
        </FoldToggle>
      ) : null}
      {plain ? null : <StepResult event={event} foldKey={foldKey} />}
    </>
  );
}

function ReadEvidence({ event, foldKey, reading }: CallProps & { reading: Reading<'read'> }) {
  const t = useT();
  return (
    <>
      <p className={`flex flex-wrap items-baseline gap-x-2 text-[12px] ${LINES}`}>
        <span className="min-w-0 font-mono text-foreground [overflow-wrap:anywhere]">
          {reading.path}
        </span>
        {reading.lines ? (
          <span className="text-muted">{lineRangeText(t, reading.lines)}</span>
        ) : null}
      </p>
      <StepResult event={event} foldKey={foldKey} />
    </>
  );
}

function DelegationEvidence({ event, foldKey, activity }: CallProps & { activity: ToolActivity }) {
  const output = event.output?.join('\n');
  const reply = recordedDelegationReply({
    ...event,
    input: event.input,
    output,
    isError: event.outputIsError,
    outputTruncated: callOutput(event)?.whole === false,
  });
  // A result that went through is read into the agents' states.
  const unread = !reply && (output === undefined || callFailed(event));
  return (
    <>
      <div className="space-y-2 px-3.5 py-2.5">
        <ToolActivityDetails activity={activity} output={output} isError={event.outputIsError} />
        {reply ? <DelegationReplyDetails reply={reply} /> : null}
      </div>
      {unread ? <StepResult event={event} foldKey={foldKey} /> : null}
    </>
  );
}

function argumentsText(event: ToolUseEvent): string {
  if (event.input === undefined) return event.detail;
  return typeof event.input === 'string' ? event.input : JSON.stringify(event.input, null, 2);
}

function CallBody({ event, foldKey }: CallProps) {
  const t = useT();
  const reading = readToolCall(event);
  if (reading?.kind === 'command') return <CommandEvidence {...{ event, foldKey, reading }} />;
  if (reading?.kind === 'change') return <ChangeEvidence {...{ event, foldKey, reading }} />;
  if (reading?.kind === 'read') return <ReadEvidence {...{ event, foldKey, reading }} />;
  const questions = askedQuestions(event);
  if (questions) {
    const answered = questions.some(({ answer }) => answer);
    return (
      <>
        <QuestionEvidence questions={questions} />
        {answered ? null : <StepResult event={event} foldKey={foldKey} />}
      </>
    );
  }
  const activity = parseToolActivity(event.tool, event.input, event.mcpServer);
  if (activity?.kind === 'delegation')
    return <DelegationEvidence {...{ event, foldKey, activity }} />;
  return (
    <>
      <FoldedText
        text={argumentsText(event)}
        limit={OUTPUT_LINES}
        label={t('transcript.call')}
        foldKey={`${foldKey}:call`}
        tone="text-foreground"
      />
      <StepResult event={event} foldKey={foldKey} />
    </>
  );
}

function CallEvidence({
  call: { event, blockKey },
  name,
  heading,
  jobId,
  onInspectEvent,
}: {
  call: StepCall;
  /** What the call goes by where its button is read alone. */
  name: string;
  heading?: string;
  jobId: string;
  onInspectEvent?: InspectEvent;
}) {
  return (
    <div className="group/call relative">
      {heading ? (
        <p className="px-3.5 pt-2.5 text-[12px] font-medium text-secondary">{heading}</p>
      ) : null}
      <div>
        <CallBody event={event} foldKey={blockKey} />
      </div>
      {onInspectEvent ? (
        <TrajectoryLink name={name} onOpen={() => onInspectEvent(event, jobId)} />
      ) : null}
    </div>
  );
}

export interface StepEvidenceProps {
  calls: StepCall[];
  /** The row's key: what it opened is remembered under it. */
  rowKey: string;
  title: string;
  jobId: string;
  onInspectEvent?: InspectEvent;
}

function StepEvidenceView({ calls, rowKey, title, jobId, onInspectEvent }: StepEvidenceProps) {
  const t = useT();
  const id = useId();
  const { open, setOpen } = useRowDisclosure(`${rowKey}:edits`, false);
  if (calls.length === 1) {
    return <CallEvidence call={calls[0]} name={title} {...{ jobId, onInspectEvent }} />;
  }
  // Every call keeps its number. A failed one is what the row's red is about, so it is not folded.
  const numbered = calls.map((call, index) => ({
    call,
    heading: t('step.editNumber', { number: index + 1, count: calls.length }),
    first: index === 0 || callFailed(call.event),
  }));
  const others = numbered.filter(({ first }) => !first).length;
  return (
    <>
      <div id={id} className="divide-y divide-border">
        {numbered
          .filter(({ first }) => open || first)
          .map(({ call, heading }) => (
            <CallEvidence
              key={call.blockKey}
              name={heading}
              {...{ call, heading, jobId, onInspectEvent }}
            />
          ))}
      </div>
      {others ? (
        <FoldToggle open={open} controls={id} onToggle={setOpen}>
          {t(others === 1 ? 'step.showOtherEdits.one' : 'step.showOtherEdits.other', {
            count: others,
          })}
        </FoldToggle>
      ) : null}
    </>
  );
}

// The row above it redraws as a running call prints.
export const StepEvidence = memo(StepEvidenceView);
