// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ReconstructedCompositionApi, ThreadCommandsApi } from '@/lib/api/agents';
import { Coverage } from '../context/commands/CommandExecutionsRail';
import { Excluded } from '../context/RequestComposition';
import { TrajectoryView } from '../trajectory/TrajectoryView';
import type { TrajectoryStep } from '../trajectory/trajectorySteps';
import type { ForkParent, InheritedSteps } from './forkLineage';
import { ForkParentProvider } from './ForkParent';

afterEach(cleanup);

const PARENT: ForkParent = {
  anchorJobId: 'p-3',
  turnNo: 3,
  title: 'Parent task',
  state: 'ready',
};

function step(key: string, jobId: string, turnNo: number, detail: string): TrajectoryStep {
  return {
    key,
    jobId,
    turnNo,
    detail,
    kind: 'assistant',
    actor: 'assistant',
    status: 'done',
    timing: { startedAt: null, endedAt: null, durationMs: null },
    sourceEvents: [],
  } as unknown as TrajectoryStep;
}

const INHERITED = [step('p2', 'p-2', 2, 'Parent reply'), step('p3', 'p-3', 3, 'Fork point')];
const OWN = [step('f4', 'f-4', 4, 'Own reply')];

function inTask(parent: ForkParent | null, children: ReactNode) {
  return render(<ForkParentProvider value={parent}>{children}</ForkParentProvider>);
}

function trajectory(inherited: InheritedSteps, parent: ForkParent = PARENT, steps = OWN) {
  return inTask(
    parent,
    <TrajectoryView
      events={[]}
      steps={[...inherited.steps, ...steps]}
      inherited={inherited}
      query=""
      onQueryChange={vi.fn()}
      filter={null}
      onFilterChange={vi.fn()}
      selectedKey={null}
      onSelectStep={vi.fn()}
      onOpenRun={vi.fn()}
    />,
  );
}

const divider = () => document.querySelector<HTMLElement>('[data-fork-divider]')!;

describe('a fork’s trajectory', () => {
  it('shows the inherited steps faded above a divider that names the task and the fork point', () => {
    trajectory({ status: 'ready', steps: INHERITED });
    expect(divider()).toHaveTextContent('Forked from “Parent task”');
    expect(divider()).toHaveTextContent('at turn 3');
    expect(divider()).toHaveTextContent('The steps above are that task’s, up to the fork.');
    expect(within(divider()).getByRole('link', { name: 'Open the original task' })).toHaveAttribute(
      'href',
      '/p-3',
    );

    const rows = [...document.querySelectorAll<HTMLElement>('[data-step-key]')];
    expect(rows.map((row) => row.dataset.stepKey)).toEqual(['p2', 'p3', 'f4']);
    // The divider sits between the last inherited step and the fork's own.
    expect(
      divider().compareDocumentPosition(rows[1]) & Node.DOCUMENT_POSITION_PRECEDING,
    ).toBeTruthy();
    expect(
      divider().compareDocumentPosition(rows[2]) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(rows[0].className).toContain('opacity-60');
    expect(rows[2].className).not.toContain('opacity-60');
    // Run details is the fork's own turns': the inherited ones belong to the other task.
    expect(screen.getAllByRole('button', { name: 'Run details ›' })).toHaveLength(1);
  });

  it('says while the inherited steps load, and when they cannot be read', () => {
    trajectory({ status: 'loading', steps: [] });
    expect(divider()).toHaveTextContent('Loading the steps this fork continues from…');
    cleanup();
    trajectory({ status: 'failed', steps: [] }, PARENT, []);
    expect(divider()).toHaveTextContent('could not be loaded');
    expect(screen.queryByText('No events recorded')).not.toBeInTheDocument();
    expect(within(divider()).queryByRole('button', { name: 'Try again' })).not.toBeInTheDocument();
  });

  it('offers to read again after a failed read', () => {
    const retry = vi.fn();
    trajectory({ status: 'failed', steps: [], retry }, PARENT, []);
    fireEvent.click(within(divider()).getByRole('button', { name: 'Try again' }));
    expect(retry).toHaveBeenCalledOnce();
  });

  it('says so when the earliest inherited steps are missing', () => {
    trajectory({ status: 'partial', steps: INHERITED });
    expect(divider()).toHaveTextContent(
      'The earliest steps this fork continues from could not be loaded. The steps above are the rest, up to the fork.',
    );
    expect(divider()).not.toHaveTextContent('The steps above are that task’s');
  });

  it('names no task and links nowhere when the task it came from was deleted', () => {
    trajectory(
      { status: 'failed', steps: [] },
      { anchorJobId: 'p-3', turnNo: 3, state: 'missing' },
    );
    expect(divider()).toHaveTextContent('Forked from a task that was deleted');
    expect(screen.queryByRole('link', { name: 'Open the original task' })).not.toBeInTheDocument();
  });
});

describe('Context’s note on copied runs', () => {
  const rebuilt = {
    excluded: {},
    copied_turns: 2,
    events_capped: false,
  } as unknown as ReconstructedCompositionApi;
  const commands = {
    coverage: {
      executions_total: 4,
      executions_covered: 4,
      truncated: false,
      copied_jobs_excluded: 2,
      results_partial: false,
      unsupported_runtimes: [],
    },
    page: { total: 4, next_cursor: null },
  } as unknown as ThreadCommandsApi;

  it('links to the task the runs are stored with', () => {
    inTask(
      PARENT,
      <>
        <Excluded rebuilt={rebuilt} />
        <Coverage page={commands} shown={4} />
      </>,
    );
    const links = screen.getAllByRole('link', { name: 'Open the original task' });
    expect(links).toHaveLength(2);
    for (const link of links) expect(link).toHaveAttribute('href', '/p-3');
  });

  it('has no link outside a fork', () => {
    inTask(null, <Excluded rebuilt={rebuilt} />);
    expect(screen.getByText(/Runs copied from the original task: 2/)).toBeInTheDocument();
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });
});
