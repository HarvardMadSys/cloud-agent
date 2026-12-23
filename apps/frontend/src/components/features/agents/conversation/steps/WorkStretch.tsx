'use client';

import { memo, useId, useLayoutEffect, useRef, type MutableRefObject, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { CrossfadeLabel, useHeldState } from '@/components/ui/CrossfadeLabel';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import type { Translator } from '@/lib/i18n/translate';
import { drawsSame } from '../drawsSame';
import { ActivityTimer, type LiveStatus } from '../LiveAgentStatus';
import { useChanged } from '../useArrivals';
import { useRowDisclosure, type RowDisclosure } from './rowDisclosure';
import { readStep } from './stepReading';
import type { ChatRow, WorkStretchBlock } from './types';

/** The anchor of a row that left the page in this draw with the focus in it. */
export type LostFocus = MutableRefObject<string | null>;

export interface WorkStretchProps {
  stretch: WorkStretchBlock;
  /** The turn ended as it should, so its failed calls were recovered from. */
  completed: boolean;
  /** What the running agent does now, while the stretch is the live turn's last block. */
  status?: LiveStatus | null;
  /** Of a row that folded into the stretch, for its toggle to take the focus. */
  lostFocus?: LostFocus;
  /** The stretch's rows as Standard draws them. Called only while it is open. */
  children: () => ReactNode;
}

const LINE =
  'inline-flex min-h-7 min-w-0 items-center gap-2.5 text-left text-[13px] leading-5 text-secondary [@media(pointer:coarse)]:min-h-11';

function stepsSaid(steps: number, t: Translator): string {
  return t(steps === 1 ? 'stretch.steps.one' : 'stretch.steps.other', { count: steps });
}

function settledWords(steps: number, failed: number, completed: boolean, t: Translator): string {
  if (steps === 0) return t('stretch.notes');
  const said = stepsSaid(steps, t);
  if (failed === 0) return said;
  return t(completed ? 'stretch.recovered' : 'stretch.failed', { steps: said, failed });
}

/** A running call by its step's title, anything else in the live status's own words. */
function liveWords({ said, agent, tool }: LiveStatus, t: Translator): string {
  return tool?.call.tool ? readStep([tool.call], t).title : t(said, { agent });
}

/** The calls of `rows` still running, which the agent is not yet "after". */
function runningCalls(rows: readonly ChatRow[]): number {
  let running = 0;
  for (const row of rows) {
    if (row.kind === 'step') {
      running += row.calls.filter(({ event }) => event.resultState === 'waiting').length;
    } else if (row.kind === 'subagent' && row.call.event.resultState === 'waiting') running += 1;
  }
  return running;
}

/** Every reading anchor of its rows, those of a subagent's own calls too. */
export function stretchAnchors({ rows }: WorkStretchBlock): string[] {
  return rows.flatMap((row) => [
    ...row.anchors,
    ...(row.kind === 'subagent' ? row.steps.flatMap((step) => step.anchors) : []),
  ]);
}

/**
 * What the agent does now, and after how many steps. The clock is beside it, and `LiveAgentStatus`
 * reads the words out: nothing announces a button's content.
 */
function LiveLine({ words, done }: { words: string; done: number }) {
  const t = useT();
  // Left unfilled, the placeholder marks where the words that change in place go.
  const [before, after] = done
    ? t('stretch.liveAfter', { steps: stepsSaid(done, t) }).split('{status}')
    : [];
  return (
    <>
      <span aria-hidden="true" className="flex h-4 w-4 shrink-0 items-center justify-center">
        <span className="h-2 w-2 ui-pulse rounded-full bg-blue-500 motion-reduce:animate-none" />
      </span>
      <span className="flex min-w-0 items-baseline">
        {before ? <span className="shrink-0 whitespace-pre">{before}</span> : null}
        <span title={words} className="min-w-0 truncate font-medium text-foreground">
          <CrossfadeLabel id={words} className="max-w-full align-bottom">
            {words}
          </CrossfadeLabel>
        </span>
        {after ? <span className="shrink-0 whitespace-pre">{after}</span> : null}
      </span>
    </>
  );
}

interface StretchLineProps {
  stretchKey: string;
  anchors: readonly string[];
  steps: number;
  failed: number;
  /** The steps that are over. */
  done: number;
  completed: boolean;
  status: LiveStatus | null;
  disclosure: RowDisclosure;
  /** It has rows to open to: Standard's, which leave reasoning out. */
  openable: boolean;
  lostFocus?: LostFocus;
  /** The rows, while open. */
  body: ReactNode;
}

function StretchLineView({
  stretchKey,
  anchors,
  steps,
  failed,
  done,
  completed,
  status,
  disclosure: { open: chosen, setOpen, arrive },
  openable,
  lostFocus,
  body,
}: StretchLineProps) {
  const t = useT();
  const bodyId = useId();
  const open = openable && chosen;
  const toggle = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    const lost = lostFocus?.current;
    if (lost && anchors.includes(lost)) toggle.current?.focus({ preventScroll: true });
  }, [lostFocus, anchors]);
  // As `LiveAgentStatus` does: said long enough to read, and over at once when the run is.
  const doing = status ? [stretchKey, ...status.activity].join(':') : '';
  const live = useHeldState(status && { ...status, doing, done }, doing, !status);
  // The run ended with the reader watching: what it came to takes the live words' place.
  const settled = useChanged(live !== null) && !live;
  const words = live ? liveWords(live, t) : settledWords(steps, failed, completed, t);
  const said = live ? (
    <LiveLine words={words} done={live.done} />
  ) : (
    <>
      <span className="flex h-4 w-4 shrink-0 items-center justify-center">
        <DisclosureChevron open={open} />
      </span>
      <span className="min-w-0">{words}</span>
    </>
  );
  return (
    <section data-work-stretch="">
      <div
        // Open, its rows carry their own anchors, and the line is only followed as it moves.
        {...(open ? { 'data-glide-row': '' } : { 'data-block-key': anchors[0] })}
        className="relative my-1 flex min-w-0 items-center gap-1.5 text-[13px] leading-5 text-secondary"
      >
        {(open ? [] : anchors.slice(1)).map((anchor) => (
          <span
            key={anchor}
            data-block-key={anchor}
            aria-hidden="true"
            className="pointer-events-none absolute inset-0"
          />
        ))}
        {openable ? (
          <button
            ref={toggle}
            type="button"
            aria-expanded={open}
            aria-controls={bodyId}
            onClick={() => setOpen(!open)}
            className={`ui-focus-ring ui-press-wide rounded-md hover:text-foreground ${LINE} ${
              settled ? 'ui-enter' : ''
            }`}
          >
            {said}
          </button>
        ) : (
          <div className={LINE}>{said}</div>
        )}
        {live ? (
          <>
            <span aria-hidden="true" className="shrink-0">
              ·
            </span>
            <ActivityTimer key={live.doing} startedAt={live.startedAt} />
          </>
        ) : null}
      </div>
      <div
        id={bodyId}
        hidden={!open}
        // No more than a fade: the reading position is found from its rows' tops.
        className={`ml-2 border-l border-border pb-2 pl-[17px] ${arrive ? 'ui-enter' : ''}`}
      >
        {body}
      </div>
    </section>
  );
}

function sameStatus(one: LiveStatus | null, other: LiveStatus | null): boolean {
  if (one === other) return true;
  if (!one || !other) return false;
  return (
    one.said === other.said &&
    one.agent === other.agent &&
    one.startedAt === other.startedAt &&
    one.tool?.call === other.tool?.call &&
    one.activity.join(':') === other.activity.join(':')
  );
}

// A streamed event changes the newest rows, not the stretches before them.
const StretchLine = memo(
  StretchLineView,
  (previous, next) =>
    previous.stretchKey === next.stretchKey &&
    previous.steps === next.steps &&
    previous.failed === next.failed &&
    previous.done === next.done &&
    previous.completed === next.completed &&
    previous.disclosure === next.disclosure &&
    previous.openable === next.openable &&
    previous.anchors.length === next.anchors.length &&
    previous.anchors.every((anchor, index) => anchor === next.anchors[index]) &&
    sameStatus(previous.status, next.status) &&
    drawsSame(previous.body, next.body),
);

/** A stretch of work as Compact's one line, which opens to its rows. */
export function WorkStretch({
  stretch,
  completed,
  status = null,
  lostFocus,
  children,
}: WorkStretchProps) {
  const disclosure = useRowDisclosure(`stretch:${stretch.key}`, false);
  const openable = stretch.rows.some((row) => row.kind !== 'reasoning');
  return (
    <StretchLine
      stretchKey={stretch.key}
      anchors={stretchAnchors(stretch)}
      steps={stretch.steps}
      failed={stretch.failed}
      done={Math.max(0, stretch.steps - runningCalls(stretch.rows))}
      completed={completed}
      status={status}
      disclosure={disclosure}
      openable={openable}
      lostFocus={lostFocus}
      body={openable && disclosure.open ? children() : null}
    />
  );
}
