// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { useMemo, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentThreadEventApi } from '@/lib/api/agents';
import { TrajectoryView } from './TrajectoryView';
import type { StepFilter } from './trajectoryNavigation';
import { buildTrajectorySteps, type StoredEvent } from './trajectorySteps';

// A row reads a common call as what it asked for: a command's description and
// `$ command`, a read's file and lines, a change's file and the lines it adds
// and removes. It stays one line; the inspector has the rest.

afterEach(cleanup);

function event(over: Partial<AgentThreadEventApi> & { id: number }): AgentThreadEventApi {
  return {
    attempt_id: 1,
    seq: over.id,
    event_type: 'message',
    payload: {},
    created_at: '2026-08-19T10:00:00.000Z',
    job_id: 'ajob_1',
    turn_no: 1,
    ...over,
  } as AgentThreadEventApi;
}

/** A call and, when given, the result that answered it. */
function call(
  id: number,
  name: string,
  input: unknown,
  result?: { content: string; is_error?: boolean },
  extra: Record<string, unknown> = {},
): AgentThreadEventApi[] {
  const events = [
    event({ id: id * 2, event_type: 'tool_use', payload: { id: `t${id}`, name, input, ...extra } }),
  ];
  if (result) {
    const payload = { tool_use_id: `t${id}`, ...result };
    events.push(event({ id: id * 2 + 1, event_type: 'tool_result', payload }));
  }
  return events;
}

function Harness({ events }: { events: StoredEvent[] }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<StepFilter | null>(null);
  const steps = useMemo(() => buildTrajectorySteps(events), [events]);
  return (
    <TrajectoryView
      events={events}
      steps={steps}
      query={query}
      onQueryChange={setQuery}
      filter={filter}
      onFilterChange={setFilter}
      selectedKey={null}
      onSelectStep={vi.fn()}
      onOpenRun={vi.fn()}
    />
  );
}

/** The row of the step whose label reads `label`, the nth such. */
function row(label: string, nth = 0): HTMLElement {
  return screen.getAllByText(label, { selector: 'span' })[nth].closest('button')!;
}

const EVENTS = [
  ...call(
    1,
    'Bash',
    { command: 'npm test -- --run', description: 'Run the unit tests' },
    { content: '12 passed' },
  ),
  ...call(
    2,
    'Edit',
    {
      file_path: 'src/app.ts',
      old_string: 'const b = 2;',
      new_string: 'const b = 3;\nconst c = 4;',
    },
    { content: 'The file src/app.ts has been updated. Here is the result of running cat -n' },
  ),
  ...call(
    3,
    'Read',
    { file_path: 'src/router.ts', offset: 20, limit: 40 },
    { content: '    20→import x' },
  ),
  ...call(4, 'Write', { file_path: 'notes.md', content: '# Notes\n\nOne\n' }, { content: 'ok' }),
  ...call(
    5,
    'Edit',
    { file_path: 'src/gone.ts', old_string: 'a', new_string: 'b' },
    { content: 'String to replace not found in file.', is_error: true },
  ),
  ...call(6, 'Run tests', { command: 'pytest -q' }, { content: '3 passed' }, { kind: 'execute' }),
  ...call(7, 'Grep', { pattern: 'TODO', path: 'src' }, { content: 'src/a.ts' }),
];

describe('a trajectory row of a common call', () => {
  it('reads a command as its description, then `$ command`, then its output', () => {
    render(<Harness events={EVENTS} />);
    const bash = row('Bash');
    expect(bash).toHaveTextContent('Run the unit tests$ npm test -- --run→12 passed');
    // The prompt is drawn, not part of the command's text.
    expect(within(bash).getByText('npm test -- --run')).toBeInTheDocument();
    expect(bash).not.toHaveTextContent('"command"');
    // An ACP agent's call is read by the kind it recorded, under its own title.
    expect(row('Run tests')).toHaveTextContent('$ pytest -q→3 passed');
  });

  it('shows the last line a command printed, where it says how it ended', () => {
    const output = [
      'Exit code 1',
      'collected 3 items',
      '',
      'FAILED test_a',
      '1 failed, 2 passed',
      '',
    ];
    const events = call(
      1,
      'Bash',
      { command: 'pytest -q' },
      {
        content: output.join('\n'),
        is_error: true,
      },
    );
    render(<Harness events={events} />);
    expect(row('Bash')).toHaveTextContent(/\$ pytest -q→1 failed, 2 passedFailed/);
    expect(row('Bash')).not.toHaveTextContent('collected 3 items');
  });

  it('reads a change as its file and counts, and a read as its file and lines', () => {
    render(<Harness events={EVENTS} />);
    // The role, the tool, what it asked for, and its duration: nothing it returned.
    expect(row('Edit')).toHaveTextContent(/^tool\s*Editsrc\/app\.ts\+2 −10ms$/);
    expect(row('Read')).toHaveTextContent(/^tool\s*Readsrc\/router\.tslines 20–590ms$/);
    expect(row('Write')).toHaveTextContent(/^tool\s*Writenotes\.md\+30ms$/);
  });

  it('shows what a change returned only when it failed', () => {
    render(<Harness events={EVENTS} />);
    expect(row('Edit')).not.toHaveTextContent('has been updated');
    expect(row('Edit', 1)).toHaveTextContent(
      'src/gone.ts+1 −1→String to replace not found in file.',
    );
  });

  it('keeps any other call as recorded', () => {
    render(<Harness events={EVENTS} />);
    expect(row('Grep')).toHaveTextContent('{"pattern":"TODO","path":"src"}→src/a.ts');
  });

  it('finds a row by the words it shows', () => {
    render(<Harness events={EVENTS} />);
    const search = screen.getByLabelText('Search steps');
    fireEvent.change(search, { target: { value: '$ npm test' } });
    expect(screen.getByText('1 of 7')).toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'lines 20–59' } });
    expect(screen.getByText('1 of 7')).toBeInTheDocument();
    expect(row('Read')).toBeInTheDocument();
  });
});
