// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { call, event } from '@/test/storedEvents';
import { Harness } from '@/test/trajectoryHarness';
import { TrajectoryView } from './TrajectoryView';
import { filterCounts } from './trajectoryNavigation';
import { buildTrajectorySteps } from './trajectorySteps';
import { executionSteps } from './trajectoryStepText';

afterEach(cleanup);

function row(label: string): HTMLElement {
  return screen.getAllByText(label, { selector: 'span' })[0].closest('button')!;
}

describe('a readable trajectory row', () => {
  it('reads a task-list call as the to-do it added, moved or wrote', () => {
    render(
      <Harness
        events={[
          ...call(
            1,
            'TaskCreate',
            { subject: 'Write analyze.py', description: 'Parse the log', activeForm: 'Writing' },
            { content: 'Task #2 created successfully: Write analyze.py' },
          ),
          ...call(2, 'TaskUpdate', { taskId: '2', status: 'in_progress' }, { content: 'ok' }),
          ...call(
            3,
            'TodoWrite',
            {
              todos: [
                { content: 'Generate logs', status: 'completed' },
                { content: 'Write tests', status: 'pending' },
              ],
            },
            { content: 'ok' },
          ),
        ]}
      />,
    );
    // The other two are the steps of to-do #2, whose section starts folded.
    fireEvent.click(screen.getByRole('button', { name: /^#2 Write analyze\.py/ }));
    expect(row('TaskCreate')).toHaveTextContent('Added to-do #2 · Write analyze.py');
    expect(row('TaskCreate')).not.toHaveTextContent('"subject"');
    expect(row('TaskUpdate')).toHaveTextContent('To-do #2 → In progress');
    expect(row('TodoWrite')).toHaveTextContent('Wrote 2 to-dos · 1 done');
  });

  it('shows an MCP tool named like a task call with the arguments it was given', () => {
    render(
      <Harness
        events={call(
          1,
          'mcp__board__TaskCreate',
          { subject: 'Deploy card' },
          { content: 'Task #1 created successfully: Deploy card' },
        )}
      />,
    );
    expect(screen.getByText('{"subject":"Deploy card"}')).toBeInTheDocument();
    expect(screen.queryByText(/Added to-do/)).not.toBeInTheDocument();
  });

  it('draws code in a message and a to-do without its backticks, and finds it as shown', () => {
    const cut = `Check \`${'long/'.repeat(40)}name.py\``;
    render(
      <Harness
        events={[
          event({ id: 1, payload: { text: 'Open `src/a.py` and ``b`c``.', usage_id: 'm1' } }),
          event({ id: 30, payload: { text: 'One ` alone', usage_id: 'm2' } }),
          event({ id: 31, payload: { text: cut, usage_id: 'm3' } }),
          ...call(
            20,
            'TaskCreate',
            { subject: 'Fix `slugify`' },
            { content: 'Task #1 created successfully: Fix `slugify`' },
          ),
          ...call(21, 'Grep', { pattern: '`raw`' }, { content: 'none' }),
        ]}
      />,
    );
    expect(screen.getByText('src/a.py', { selector: 'code' })).toHaveClass('font-mono');
    expect(screen.getByText('b`c', { selector: 'code' })).toBeInTheDocument();
    expect(row('TaskCreate')).toHaveTextContent('Added to-do #1 · Fix slugify');
    // A mark without its pair is a character of the text, also where the preview was cut.
    expect(screen.getByText('One ` alone')).toBeInTheDocument();
    expect(screen.getByText(/^Check `long\/long.*…$/)).toBeInTheDocument();
    // A call's arguments are data and keep theirs.
    expect(row('Grep')).toHaveTextContent('{"pattern":"`raw`"}');

    fireEvent.change(screen.getByLabelText('Search steps'), {
      target: { value: 'open src/a.py and' },
    });
    expect(screen.getByText('1 of 5')).toBeInTheDocument();
  });

  it('keeps an unpaired backtick of a cut preview, and the code after it', () => {
    const text = `Fix \` then \`\`x\`\` and ${'more words '.repeat(20)}`;
    render(<Harness events={[event({ id: 1, payload: { text, usage_id: 'm1' } })]} />);
    const line = screen.getByText('x', { selector: 'code' }).closest('button')!;
    expect(line).toHaveTextContent(/Fix ` then x and more words .*…$/);
    expect(line.querySelectorAll('code')).toHaveLength(1);
  });

  it('leaves out a fence’s language, and finds the row by what it shows', () => {
    const texts = [
      'Run:\n```bash\nnpm test\n```\nthen stop',
      'Plain:\n```\nnpm ci\n```',
      'Inline ```npm run lint``` too',
    ];
    const events = texts.map((text, index) =>
      event({ id: index + 1, payload: { text, usage_id: `m${index}` } }),
    );
    render(<Harness events={events} />);
    const fence = screen.getByText('npm test', { selector: 'code' });
    expect(fence.closest('button')).toHaveTextContent('Run: npm test then stop');
    for (const code of ['npm ci', 'npm run lint']) {
      expect(screen.getByText(code, { selector: 'code' })).toBeInTheDocument();
    }

    const search = screen.getByLabelText('Search steps');
    fireEvent.change(search, { target: { value: 'run: npm test then' } });
    expect(screen.getByText('1 of 3')).toBeInTheDocument();
    fireEvent.change(search, { target: { value: 'bash' } });
    expect(screen.getByText('0 of 3')).toBeInTheDocument();
  });

  it('keeps the recorded row for a task call it cannot honestly put in words', () => {
    render(
      <Harness
        events={[
          ...call(
            1,
            'TaskCreate',
            { subject: 'Write analyze.py' },
            { content: 'Task list is full', is_error: true },
          ),
          ...call(2, 'TaskCreate', { description: 'No subject' }, { content: 'ok' }),
          ...call(3, 'TaskUpdate', { taskId: 3, status: 'completed' }, { content: 'ok' }),
        ]}
      />,
    );
    // A failed create added nothing, and one without a subject has nothing to name.
    expect(row('TaskCreate')).not.toHaveTextContent('Added to-do');
    expect(
      screen.getAllByText('TaskCreate', { selector: 'span' })[1].closest('button'),
    ).not.toHaveTextContent('Added to-do');
    expect(row('TaskUpdate')).toHaveTextContent('To-do #3 → Done');
  });

  it('counts an edit of only a final line break as a change', () => {
    render(
      <Harness
        events={call(
          1,
          'Edit',
          { file_path: 'a.txt', old_string: 'a\n', new_string: 'a' },
          { content: 'ok' },
        )}
      />,
    );
    expect(row('Edit')).not.toHaveTextContent('no change');
  });

  it('drops the wrapper tag from an error and says when an edit changed nothing', () => {
    render(
      <Harness
        events={call(
          1,
          'Edit',
          { file_path: 'src/a.ts', old_string: 'same', new_string: 'same' },
          {
            content:
              '<tool_use_error>No changes to make: old_string and new_string are exactly the same.</tool_use_error>',
            is_error: true,
          },
        )}
      />,
    );
    const edit = row('Edit');
    expect(edit).toHaveTextContent('no change');
    expect(edit).not.toHaveTextContent('+0');
    expect(edit).toHaveTextContent('No changes to make');
    expect(edit).not.toHaveTextContent('<tool_use_error>');
  });

  it('says an assistant step without text made calls, rather than showing nothing', () => {
    render(
      <Harness
        events={[
          event({
            id: 1,
            event_type: 'tool_use',
            payload: { id: 't1', name: 'Bash', input: { command: 'ls' }, usage_id: 'm1' },
          }),
          event({
            id: 2,
            event_type: 'message',
            payload: { type: 'thinking', text: '', usage_id: 'm1' },
          }),
        ]}
      />,
    );
    for (const badge of screen.queryAllByText('Assistant', { selector: 'span' })) {
      expect(badge.closest('button')!.textContent!.replace('Assistant', '').trim()).not.toBe('');
    }
  });
});

describe('the filter chips', () => {
  it('split every step between the User, Assistant, Tools and Other lanes', () => {
    const steps = executionSteps(
      buildTrajectorySteps([
        event({ id: 1, event_type: 'user_message', payload: { text: 'Go' } }),
        event({ id: 2, event_type: 'message', payload: { text: 'On it.', usage_id: 'm1' } }),
        ...call(2, 'Bash', { command: 'ls' }, { content: 'a' }),
        event({ id: 9, event_type: 'lifecycle', payload: { phase: 'sandbox_ready' } }),
        event({ id: 10, event_type: 'error', payload: { message: 'warning' } }),
      ]),
    );
    const counts = filterCounts(steps);
    expect(counts.input + counts.model + counts.tools + counts.other).toBe(steps.length);
  });

  it('show an Other chip that says what it holds', () => {
    render(
      <Harness
        events={[event({ id: 1, event_type: 'message', payload: { text: 'Hi', usage_id: 'm' } })]}
      />,
    );
    const other = screen.getByRole('button', { name: /^Other/ });
    expect(other).toHaveAttribute('title', expect.stringContaining('Run outcomes'));
  });
});

describe('a row’s duration', () => {
  function Rows({ selected }: { selected: boolean }) {
    const events = call(1, 'Bash', { command: 'ls' }, { content: 'a' });
    const steps = buildTrajectorySteps(events);
    return (
      <TrajectoryView
        events={events}
        steps={steps}
        query=""
        onQueryChange={vi.fn()}
        filter={null}
        onFilterChange={vi.fn()}
        selectedKey={selected ? steps[0].key : null}
        onSelectStep={vi.fn()}
        onOpenRun={vi.fn()}
      />
    );
  }

  it('gives way in a narrow list only while the inspector is open', () => {
    const { rerender, container } = render(<Rows selected={false} />);
    const duration = () => container.querySelector('[data-step-duration]');
    expect(duration()).not.toBeNull();
    expect(duration()).not.toHaveClass('hidden');
    rerender(<Rows selected />);
    expect(duration()).toHaveClass('hidden');
  });
});
