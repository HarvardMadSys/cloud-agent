import { useMemo, useState, type ComponentProps } from 'react';
import { vi } from 'vitest';

import { TrajectoryInspector } from '@/components/features/agents/trajectory/TrajectoryInspector';
import type { InspectorSelection } from '@/components/features/agents/trajectory/trajectoryInspectorTabs';
import { TrajectoryView } from '@/components/features/agents/trajectory/TrajectoryView';
import type { StepFilter } from '@/components/features/agents/trajectory/trajectoryNavigation';
import {
  createStepsReader,
  type StepTurn,
  type TrajectoryStep,
} from '@/components/features/agents/trajectory/trajectorySteps';
import type { AgentJob } from '@/components/features/agents/types';
import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';

/** The steps of `attempts`, and the prompts of the turns in `rows`. */
export function stepsOf(attempts: AttemptLog[], rows: readonly StepTurn[] = []): TrajectoryStep[] {
  return createStepsReader()(withRead(NO_TRAJECTORY, attempts), rows);
}

/** A TrajectoryView whose search, filter and selection are kept as the page keeps them. */
export function Harness({
  attempts,
  jobs,
  rows = jobs,
  initialQuery = '',
  initialKey = null,
  onOpenRun = vi.fn(),
  onSelectStep,
  ...view
}: {
  attempts: AttemptLog[];
  /** The turns whose prompts are steps: those of `jobs` unless given. */
  rows?: readonly StepTurn[];
  initialQuery?: string;
  /** The step that is selected at first. */
  initialKey?: string | null;
} & Partial<ComponentProps<typeof TrajectoryView>>) {
  const [query, setQuery] = useState(initialQuery);
  const [filter, setFilter] = useState<StepFilter | null>(null);
  const [selected, setSelected] = useState(initialKey);
  // Memoized as the page does: a query change must not rebuild the steps.
  const steps = useMemo(() => stepsOf(attempts, rows), [attempts, rows]);
  return (
    <TrajectoryView
      jobId={attempts.at(-1)?.job_id ?? ''}
      steps={steps}
      jobs={jobs}
      query={query}
      onQueryChange={setQuery}
      filter={filter}
      onFilterChange={setFilter}
      selectedKey={selected}
      onSelectStep={(key) => {
        setSelected(key);
        onSelectStep?.(key);
      }}
      onOpenRun={onOpenRun}
      {...view}
    />
  );
}

/** The inspector of a step or a run, whose selection is kept as the page keeps it. */
export function InspectorHarness({
  attempts,
  jobs = [],
  selection: initial,
  query = '',
  onClearQuery = vi.fn(),
  filter = null,
  onClearFilter = vi.fn(),
}: {
  attempts: AttemptLog[];
  /** The turns' rows, which also give the steps of their prompts. */
  jobs?: AgentJobApi[];
  selection: InspectorSelection;
  query?: string;
  onClearQuery?: () => void;
  filter?: StepFilter | null;
  onClearFilter?: () => void;
}) {
  const [selection, setSelection] = useState(initial);
  const { job_id: id = 'ajob_1', turn_no: turnNo = 1 } = attempts.at(-1) ?? {};
  return (
    <TrajectoryInspector
      {...{ selection, jobs, query, onClearQuery, filter, onClearFilter }}
      steps={stepsOf(attempts, jobs)}
      trajectory={withRead(NO_TRAJECTORY, attempts)}
      currentJob={{ id, turnNo, runtime: 'claude-code', model: 'qwen-test' } as AgentJob}
      onSelectTab={(tab) => setSelection((current) => ({ ...current, tab }) as InspectorSelection)}
      onSelectStep={(stepKey) => setSelection({ kind: 'step', stepKey, tab: 'summary' })}
      onClose={vi.fn()}
      onOpenGitDiff={vi.fn()}
    />
  );
}
