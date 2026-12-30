'use client';

// The steps between two things the agent said, held together on one ground. Standard draws the
// first few of a long run, and its last line opens the rest above itself.

import { useId, type ReactNode } from 'react';

import { useT } from '@/components/providers';
import { DisclosureChevron } from '@/components/ui/DisclosureChevron';
import { OverlaidAnchors } from '../StatusRows';
import { rowsBeforeFold } from './chatRows';
import { useKeptRows, useRowDisclosure } from './rowDisclosure';
import { failedSteps, rowSteps } from './rowOutcome';
import { FAILED_INK, GROUP_GROUND } from './StepHeader';
import { GROUP_ROWS, type ChatRow, type StepGroupBlock } from './types';

export interface StepGroupProps {
  group: StepGroupBlock;
  /** Folds what is more than a few rows: the Standard level. */
  folds: boolean;
  children: (row: ChatRow) => ReactNode;
}

/** Reasoning alone is a line of the transcript, as it is before the first step joins it. */
export function hasGround({ rows }: StepGroupBlock): boolean {
  return rows.some(({ kind }) => kind !== 'reasoning');
}

function sum(rows: readonly ChatRow[], count: (row: ChatRow) => number): number {
  return rows.reduce((total, row) => total + count(row), 0);
}

/** Every reading anchor of a row, those of a subagent's own calls too. */
export function rowAnchors(row: ChatRow): string[] {
  return row.kind === 'subagent'
    ? [...row.anchors, ...row.steps.flatMap((step) => step.anchors)]
    : row.anchors;
}

/** The last line of a long group: how many steps it folds, and that some of them failed. */
function FoldLine({
  rows,
  open,
  controls,
  onToggle,
}: {
  rows: readonly ChatRow[];
  open: boolean;
  controls: string;
  onToggle: () => void;
}) {
  const t = useT();
  const steps = sum(rows, rowSteps);
  const failed = sum(rows, failedSteps);
  const [first, ...others] = open ? [] : rows.flatMap(rowAnchors);
  return (
    <div data-block-key={first} data-glide-row="" className="relative">
      <OverlaidAnchors anchors={others} />
      <button
        type="button"
        aria-expanded={open}
        aria-controls={controls}
        data-opens-above=""
        onClick={onToggle}
        className="ui-focus-ring ui-press-wide -mx-2.5 flex min-h-8 items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-left text-[14px] leading-5 phone:text-[15px] text-muted hover:text-foreground [@media(pointer:coarse)]:min-h-11"
      >
        <span className="flex h-5 w-4 shrink-0 items-center justify-center">
          <DisclosureChevron open={open} atEnd />
        </span>
        <span className="min-w-0">
          {open
            ? t('group.fewer')
            : t(steps === 1 ? 'group.more.one' : 'group.more.other', { count: steps })}
          {!open && failed ? (
            <>
              <span aria-hidden="true"> · </span>
              <span className={FAILED_INK}>{t('group.failed', { count: failed })}</span>
            </>
          ) : null}
        </span>
      </button>
    </div>
  );
}

export function StepGroup({ group, folds, children }: StepGroupProps) {
  const { rows } = group;
  const id = useId();
  const { open, setOpen, arrive } = useRowDisclosure(group.key, false);
  const kept = useKeptRows();
  const drawn = folds ? rowsBeforeFold(group, kept) : rows.length;
  const rest = rows.slice(drawn);
  const drawRow = (row: ChatRow, index: number) => {
    if (!folds || index < GROUP_ROWS) return children(row);
    // The next steps would fold it, but not from under the reader.
    const keep = () => kept.add(row.key);
    return (
      <div key={row.key} onFocus={keep} onPointerDown={keep}>
        {children(row)}
      </div>
    );
  };
  return (
    <div data-step-group="" className={hasGround(group) ? GROUP_GROUND : undefined}>
      {rows.slice(0, drawn).map(drawRow)}
      {rest.length ? (
        <>
          <div id={id} className={arrive ? 'ui-enter' : undefined}>
            {open ? rest.map(children) : null}
          </div>
          <FoldLine rows={rest} open={open} controls={id} onToggle={() => setOpen(!open)} />
        </>
      ) : null}
    </div>
  );
}
