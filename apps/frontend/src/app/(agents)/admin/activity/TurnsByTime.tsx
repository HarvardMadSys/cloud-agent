'use client';

import { useCallback, useState, type KeyboardEvent } from 'react';

import { Button } from '@/components/ui/Button';
import { stepTarget } from '@/components/ui/listKeys';
import { useTouchScreen } from '@/lib/touchScreen';
import { Section } from '@/components/ui/Section';
import type { AdminRunCounts } from '@/lib/api/adminRuns';

import { useAdminView } from '../adminKept';
import { turnCounts } from '../reads/activity';
import { number } from '../shared';
import { useAdminRead } from '../useAdminRead';
import type { ActivitySelection } from './filters';
import styles from './turnsByTime.module.css';
import {
  holdsPicked,
  isPicked,
  pickedOf,
  stepHours,
  stepLabels,
  stepName,
  turnSteps,
  type Picked,
  type TurnStep,
} from './turnSteps';

/** Under this width the plot is a phone's, and lower. A finger needs wide columns at any width. */
const NARROW_PX = 560;
const PLOT_PX = { wide: 128, narrow: 108 };
const COLUMN_PX = { mouse: 7, finger: 24 };
const NO_STEPS: TurnStep[] = [];
/** Room under the baseline while hardly anything failed, for the word beside it. */
const LEAST_BELOW_PX = 24;

/** How wide the plot is, null until it is drawn, its height, and how narrow a column can be. */
function useWidth() {
  const [width, setWidth] = useState<number | null>(null);
  const watch = useCallback((element: HTMLDivElement | null) => {
    if (!element) return;
    const measure = () => setWidth(element.clientWidth || 1000);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  const narrow = width !== null && width < NARROW_PX;
  const finger = useTouchScreen() || narrow;
  return {
    width,
    height: PLOT_PX[narrow ? 'narrow' : 'wide'],
    column: COLUMN_PX[finger ? 'finger' : 'mouse'],
    watch,
  };
}

/**
 * When the turns of the list were created, and how many of them failed. Its days and hours are in
 * UTC, as those of Usage are. It keeps its period, and all of the results, whatever is picked.
 */
export function TurnsByTime({
  view: { days, filters, picked, error },
  refreshKey,
  onPick,
  onDenied,
}: {
  view: ActivitySelection;
  refreshKey: number;
  onPick: (picked: Picked | null) => void;
  onDenied: () => void;
}) {
  const { state: _state, limit: _limit, ...held } = filters;
  const read = useAdminRead(
    useAdminView(turnCounts, days, { ...held, step_hours: stepHours(filters) }),
    refreshKey,
    onDenied,
    error === null,
  );
  const { width, height, column, watch } = useWidth();
  const [at, setAt] = useState<number | null>(null);
  const steps =
    read.data && width !== null
      ? turnSteps(read.data, Math.max(1, Math.floor(width / column)))
      : NO_STEPS;
  if (error !== null) return null;
  return (
    <Section title="By time created" className="relative">
      <Reading
        step={steps[at ?? -1] ?? null}
        picked={picked}
        counts={read.data}
        onRetry={read.stale ? read.retry : undefined}
      />
      <div className={styles.plot} data-stale={read.stale || undefined}>
        <div ref={watch} className={styles.area} style={{ height }}>
          {steps.length ? (
            <Columns
              steps={steps}
              height={height}
              at={at !== null && at < steps.length ? at : null}
              picked={picked}
              onPoint={setAt}
              onPick={onPick}
            />
          ) : null}
          {!read.data && read.error !== null ? (
            <p className="flex h-full items-center justify-center gap-2 text-[13px] text-secondary">
              The times could not be read.
              <Button look="secondary" size="sm" onClick={read.retry}>
                Try again
              </Button>
            </p>
          ) : null}
        </div>
        <div aria-hidden className={styles.dates}>
          {stepLabels(steps, width ?? 0).map(({ index, text }) => (
            <span key={index} style={{ left: `${(index / steps.length) * 100}%` }}>
              {text}
            </span>
          ))}
        </div>
      </div>
    </Section>
  );
}

const turnWords = (turns: number) => `${number(turns)} ${turns === 1 ? 'turn' : 'turns'}`;
const failedWords = (failed: number) => (failed === 0 ? 'none failed' : `${number(failed)} failed`);

/**
 * The turns that were created in the hours picked, however wide the columns are drawn. Null for
 * hours outside the period, as an old link can name: they are not counted.
 */
function pickedCount(picked: Picked, { since: first, until: last, counts }: AdminRunCounts) {
  const [since, until] = [Date.parse(picked.since), Date.parse(picked.until)];
  if (until <= Date.parse(first) || since >= Date.parse(last)) return null;
  const within = counts.filter((one) => {
    const at = Date.parse(one.since);
    return since <= at && at < until;
  });
  return total(within);
}

const total = (counts: { turns: number; failed: number }[]) => ({
  turns: counts.reduce((sum, { turns }) => sum + turns, 0),
  failed: counts.reduce((sum, { failed }) => sum + failed, 0),
});

/** The column pointed at, else the hours picked, else all of the period. */
function Reading({
  step: pointed,
  picked,
  counts,
  onRetry,
}: {
  step: TurnStep | null;
  picked: Picked | null;
  counts: AdminRunCounts | null;
  /** Given while the counts are older than the rows, because a Refresh could not read them. */
  onRetry?: () => void;
}) {
  if (onRetry)
    return (
      <p role="status" className={styles.reading}>
        Could not refresh{' '}
        <Button look="ghost" size="sm" onClick={onRetry} className="!px-2">
          Try again
        </Button>
      </p>
    );
  const named = pointed ?? (counts && picked);
  const shown =
    pointed ?? (counts && (picked ? pickedCount(picked, counts) : total(counts.counts)));
  return (
    <p aria-hidden className={styles.reading}>
      {named ? (
        <>
          <span className="text-foreground">{stepName(named)}</span> UTC{shown ? ' · ' : null}
        </>
      ) : null}
      {shown ? <Counted {...shown} /> : null}
    </p>
  );
}

function Counted({ turns, failed }: { turns: number; failed: number }) {
  return (
    <>
      <span className="text-foreground">{turns === 0 ? 'No turns' : turnWords(turns)}</span>
      {turns > 0 ? (
        <>
          {' · '}
          {failed > 0 ? <span className={styles.swatch} /> : null}
          {failedWords(failed)}
        </>
      ) : null}
    </>
  );
}

const said = (step: TurnStep) =>
  `${stepName(step)} UTC, ${turnWords(step.turns)}, ${failedWords(step.failed)}`;

/** One scale both ways: what did not fail above the baseline, and what failed below it. */
function Columns({
  steps,
  height,
  at,
  picked,
  onPoint,
  onPick,
}: {
  steps: TurnStep[];
  height: number;
  at: number | null;
  picked: Picked | null;
  onPoint: (index: number | null) => void;
  onPick: (picked: Picked | null) => void;
}) {
  const peak = Math.max(1, ...steps.map((step) => step.turns - step.failed));
  const worst = Math.max(0, ...steps.map((step) => step.failed));
  const below = Math.max(LEAST_BELOW_PX, ((height - 1) * worst) / (peak + worst));
  const above = height - 1 - below;
  const scale = Math.min(above / peak, below / Math.max(1, worst));
  const long = (turns: number) => (turns === 0 ? 0 : Math.max(2, turns * scale));
  const any = steps.some((step) => step.turns > step.failed);
  const chosen = steps.findIndex((step) => isPicked(step, picked));
  const several = steps.filter((step) => isPicked(step, picked)).length > 1;
  const all = total(steps);
  const summary = `${turnWords(all.turns)}, ${failedWords(all.failed)}`;

  // One of several columns that hold the hours picked, as after a phone is turned, narrows them.
  const pick = (step: TurnStep) => onPick(holdsPicked(step, picked) ? null : pickedOf(step));
  function press(event: KeyboardEvent) {
    const from = at ?? (chosen < 0 ? steps.length - 1 : chosen);
    if (event.key === 'Enter' || event.key === ' ') pick(steps[from]);
    else {
      const next = stepTarget(event, from, steps.length, { arrows: 'horizontal' });
      if (next === null) return;
      onPoint(next);
    }
    event.preventDefault();
  }

  return (
    <>
      {any ? (
        <span
          aria-hidden
          className={styles.scale}
          style={{ top: Math.max(0, above - peak * scale) }}
        >
          {number(peak)}
        </span>
      ) : null}
      {worst > 0 ? (
        <span aria-hidden className={`${styles.scale} ${styles.below}`} style={{ top: above + 5 }}>
          Failed
        </span>
      ) : null}
      <p id="turns-total" className="sr-only">
        {summary}
      </p>
      <div
        role="listbox"
        aria-label="Turns by time created"
        aria-orientation="horizontal"
        aria-multiselectable={several || undefined}
        aria-describedby="turns-total"
        aria-activedescendant={at === null ? undefined : `turns-${at}`}
        tabIndex={0}
        data-picked={chosen >= 0 || undefined}
        className={`ui-focus-ring ${styles.columns}`}
        onKeyDown={press}
        onFocus={({ currentTarget }) => {
          // A finger focuses it too, between leaving the column that it pressed and the press.
          if (at === null && currentTarget.matches(':focus-visible'))
            onPoint(chosen < 0 ? steps.length - 1 : chosen);
        }}
        onBlur={() => onPoint(null)}
        onPointerLeave={() => onPoint(null)}
      >
        {steps.map((step, index) => (
          <div
            key={step.since}
            id={`turns-${index}`}
            role="option"
            aria-selected={isPicked(step, picked)}
            aria-label={said(step)}
            data-at={index === at || undefined}
            data-partial={step.partial || undefined}
            className={styles.column}
            onPointerEnter={({ pointerType }) => {
              if (pointerType === 'mouse') onPoint(index);
            }}
            onClick={() => pick(step)}
          >
            <div className={styles.above} style={{ height: above + 1 }}>
              <span className={styles.bar} style={{ height: long(step.turns - step.failed) }} />
            </div>
            <span className={styles.failed} style={{ height: long(step.failed) }} />
          </div>
        ))}
      </div>
    </>
  );
}
