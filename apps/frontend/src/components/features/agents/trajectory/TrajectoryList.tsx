'use client';

// The step list: each turn's header, its steps in order, those of a to-do under one header that
// folds them, and in a run with to-dos the checklist below its prompt and the outcome below its
// last step.

import { Fragment, type ReactNode } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import type {
  RecordedFileSelection,
  RecordedTurnOutputs,
} from '../conversation/recordedTurnOutputs';
import type { AgentJob } from '../types';
import type { TodoSection, TrajectoryPlan } from './planSections';
import { PlanChecklist, RunOutcomeCard } from './RunPlan';
import { CallGroupHeader } from './TrajectoryCallGroup';
import { runStart } from './sandboxSetup';
import { SectionHeader, sectionRowsId, todoName } from './TrajectorySection';
import { TrajectoryStepRow, TurnHeader } from './TrajectoryStepRow';
import type { ListItem, TrajectoryRow } from './trajectoryRows';
import type { TrajectoryStep } from './trajectorySteps';
import type { CallGroupFolds } from './useCallGroups';
import { useT } from '@/components/providers';

/** What the page knows of a run's end: its row, and the outputs it recorded. */
export interface RunResults {
  jobs: readonly AgentJobApi[];
  /** The newest run, as the page has loaded it. */
  newest?: AgentJob;
  outputs?: ReadonlyMap<string, RecordedTurnOutputs | null>;
  onOpenFile?: (selection: RecordedFileSelection) => void;
}

interface TrajectoryListProps {
  items: readonly ListItem[];
  steps: readonly TrajectoryStep[];
  plan: TrajectoryPlan;
  results: RunResults;
  isOpen: (section: TodoSection) => boolean;
  onToggle: (section: TodoSection) => void;
  /** Told that the reader opens or folds something else in the list, for it to move with that. */
  onFold: () => void;
  /** The groups of repeated calls: a folded one is its line alone. */
  groups: CallGroupFolds;
  /** The section a live run is on. */
  liveKey: string | null;
  /** A search or filter is on: the list is its matches, without the runs' plans. */
  narrowed: boolean;
  selectedKey: string | null;
  /** The steps in the interval selected on the overview, or null without one. */
  focused: ReadonlySet<string> | null;
  /** The step in progress, and from when its time counts. */
  running: { key: string; startedAt?: string } | null;
  /** The fork's divider, drawn above the first of its own steps. */
  divider: ReactNode;
  onSelect: (key: string) => void;
  onOpenRun: (jobId: string, turnNo: number) => void;
}

function SectionItem({
  section,
  rows,
  open,
  children,
  list,
}: {
  section: TodoSection;
  rows: readonly TrajectoryRow[];
  open: boolean;
  children: ReactNode;
  list: TrajectoryListProps;
}) {
  const t = useT();
  const { focused, narrowed, liveKey, onToggle } = list;
  const inside = focused && section.steps.some((step) => focused.has(step.key));
  return (
    <div data-section="">
      <SectionHeader
        section={section}
        open={open}
        matching={narrowed ? rows.filter((row) => !row.context).length : null}
        ongoing={section.key === liveKey}
        tone={rows.every((row) => row.tone) ? rows[0].tone : ''}
        range={focused === null ? undefined : inside ? 'inside' : 'outside'}
        onToggle={() => onToggle(section)}
      />
      {open ? (
        <div
          id={sectionRowsId(section)}
          role="group"
          aria-label={todoName(t, section)}
          className="ml-[15px] border-l border-border"
        >
          {children}
        </div>
      ) : null}
    </div>
  );
}

function Item({ item, list }: { item: ListItem; list: TrajectoryListProps }) {
  const { plan, results, steps, narrowed, selectedKey, focused, running, groups, onSelect } = list;
  const [first] = item.rows;
  const { jobId, kind } = first.step;
  const todos = narrowed ? undefined : plan.todos.get(jobId);
  // The prompt starts its turn; a message steered in later is a user step too.
  const prompt = todos !== undefined && kind === 'user' && first.startsTurn;
  const sectionOpen = item.section === null || list.isOpen(item.section);
  const rows = (sectionOpen ? item.rows : []).flatMap((row) => {
    const group = groups.groupOf.get(row.step.key);
    const inRange = (key: string) => focused?.has(key) ?? false;
    const header =
      group && group.steps[0].key === row.step.key ? (
        <CallGroupHeader
          key={group.key}
          group={group}
          open={groups.isOpen(group)}
          tone={row.tone}
          range={
            focused === null
              ? undefined
              : group.steps.some((step) => inRange(step.key))
                ? 'inside'
                : 'outside'
          }
          onToggle={() => {
            list.onFold();
            groups.toggle(group);
          }}
        />
      ) : null;
    const step =
      !group || groups.isOpen(group) ? (
        <TrajectoryStepRow
          key={row.step.key}
          step={row.step}
          tone={row.tone}
          context={row.context}
          open={selectedKey === row.step.key}
          inspectorOpen={selectedKey !== null}
          range={focused === null ? undefined : inRange(row.step.key) ? 'inside' : 'outside'}
          running={running?.key === row.step.key ? running : undefined}
          wrap={prompt}
          grouped={group !== undefined}
          runStartedAt={row.step.setup && runStart(jobId, results.jobs, results.newest)}
          onSelect={onSelect}
        />
      ) : null;
    return [header, step].filter((node) => node !== null);
  });
  const checklist =
    todos?.tasks.length && first.startsTurn ? (
      <PlanChecklist todos={todos} tone={first.tone} />
    ) : null;
  return (
    <>
      {first.dividerBefore ? list.divider : null}
      {first.startsTurn ? <TurnHeader row={first} onOpenRun={list.onOpenRun} /> : null}
      {prompt ? null : checklist}
      {item.section ? (
        <SectionItem section={item.section} rows={item.rows} open={sectionOpen} list={list}>
          {rows}
        </SectionItem>
      ) : (
        rows
      )}
      {prompt ? checklist : null}
      {todos && item.endsTurn ? (
        <RunOutcomeCard
          job={results.jobs.find((job) => job.id === jobId)}
          tone={first.tone}
          steps={steps}
          outputs={results.outputs?.get(jobId)}
          onSelectStep={onSelect}
          onOpenFile={results.onOpenFile}
          onFold={list.onFold}
        />
      ) : null}
    </>
  );
}

export function TrajectoryList(list: TrajectoryListProps) {
  return (
    <>
      {list.items.map((item) => (
        <Fragment key={item.section?.key ?? item.rows[0].step.key}>
          <Item item={item} list={list} />
        </Fragment>
      ))}
    </>
  );
}
