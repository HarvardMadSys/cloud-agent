import { useMemo, useState } from 'react';
import { vi } from 'vitest';

import { TrajectoryView } from '@/components/features/agents/trajectory/TrajectoryView';
import type { StepFilter } from '@/components/features/agents/trajectory/trajectoryNavigation';
import {
  buildTrajectorySteps,
  type StoredEvent,
  type TurnContext,
} from '@/components/features/agents/trajectory/trajectorySteps';

/** A TrajectoryView whose search, filter and selection are kept as the page keeps them. */
export function Harness({
  events,
  context,
  initialQuery = '',
  onOpenRun = vi.fn(),
  onSelectStep,
}: {
  events: StoredEvent[];
  context?: TurnContext;
  initialQuery?: string;
  onOpenRun?: (jobId: string, turnNo: number) => void;
  onSelectStep?: (key: string) => void;
}) {
  const [query, setQuery] = useState(initialQuery);
  const [filter, setFilter] = useState<StepFilter | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  // Memoized as the page does: a query change must not rebuild the steps.
  const steps = useMemo(() => buildTrajectorySteps(events, context), [events, context]);
  return (
    <TrajectoryView
      events={events}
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
