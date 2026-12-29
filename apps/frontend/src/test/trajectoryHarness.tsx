import { useMemo, useState } from 'react';
import { vi } from 'vitest';

import { TrajectoryView } from '@/components/features/agents/trajectory/TrajectoryView';
import type { StepFilter } from '@/components/features/agents/trajectory/trajectoryNavigation';
import {
  createStepsReader,
  type StepTurn,
  type TrajectoryStep,
} from '@/components/features/agents/trajectory/trajectorySteps';
import type { AttemptLog } from '@/lib/trajectory/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';

/** The steps of `attempts`, and the prompts of the turns in `rows`. */
export function stepsOf(attempts: AttemptLog[], rows: readonly StepTurn[] = []): TrajectoryStep[] {
  return createStepsReader()(withRead(NO_TRAJECTORY, attempts), rows);
}

/** A TrajectoryView whose search, filter and selection are kept as the page keeps them. */
export function Harness({
  attempts,
  rows,
  initialQuery = '',
  onOpenRun = vi.fn(),
  onSelectStep,
}: {
  attempts: AttemptLog[];
  rows?: readonly StepTurn[];
  initialQuery?: string;
  onOpenRun?: (jobId: string, turnNo: number) => void;
  onSelectStep?: (key: string) => void;
}) {
  const [query, setQuery] = useState(initialQuery);
  const [filter, setFilter] = useState<StepFilter | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  // Memoized as the page does: a query change must not rebuild the steps.
  const steps = useMemo(() => stepsOf(attempts, rows), [attempts, rows]);
  return (
    <TrajectoryView
      jobId={attempts.at(-1)?.job_id ?? ''}
      steps={steps}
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
    />
  );
}
