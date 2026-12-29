// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { answer, attemptLog, call, happened, ownerMessage, text } from '@/test/trajectories';
import { Harness, stepsOf } from '@/test/trajectoryHarness';
import { filterCounts } from './trajectoryNavigation';
import { executionSteps } from './trajectoryStepText';

afterEach(cleanup);

const show = (...spans: Parameters<typeof attemptLog>[0]) =>
  render(<Harness attempts={[attemptLog(spans)]} />);

function row(label: string): HTMLElement {
  return screen.getAllByText(label, { selector: 'span' })[0].closest('button')!;
}

describe('a readable trajectory row', () => {
  it('reads a task-list call as the to-do it added, moved or wrote', () => {
    show(
      call(
        'TaskCreate',
        { subject: 'Write analyze.py', description: 'Parse the log', activeForm: 'Writing' },
        'Task #2 created successfully: Write analyze.py',
      ),
      call('TaskUpdate', { taskId: '2', status: 'in_progress' }, 'ok'),
      call(
        'TodoWrite',
        {
          todos: [
            { content: 'Generate logs', status: 'completed' },
            { content: 'Write tests', status: 'pending' },
          ],
        },
        'ok',
      ),
    );
    // The other two are the steps of to-do #2, whose section starts folded.
    fireEvent.click(screen.getByRole('button', { name: /^#2 Write analyze\.py/ }));
    expect(row('TaskCreate')).toHaveTextContent('Added to-do #2 · Write analyze.py');
    expect(row('TaskCreate')).not.toHaveTextContent('"subject"');
    expect(row('TaskUpdate')).toHaveTextContent('To-do #2 → In progress');
    expect(row('TodoWrite')).toHaveTextContent('Wrote 2 to-dos · 1 done');
  });

  it('shows an MCP tool named like a task call with the arguments it was given', () => {
    show(
      call(
        'mcp__board__TaskCreate',
        { subject: 'Deploy card' },
        'Task #1 created successfully: Deploy card',
      ),
    );
    expect(screen.getByText('{"subject":"Deploy card"}')).toBeInTheDocument();
    expect(screen.queryByText(/Added to-do/)).not.toBeInTheDocument();
  });

  it('draws code in a message and a to-do without its backticks, and finds it as shown', () => {
    show(
      text('Open `src/a.py` and ``b`c``.'),
      text('One ` alone'),
      text(`Check \`${'long/'.repeat(40)}name.py\``),
      call(
        'TaskCreate',
        { subject: 'Fix `slugify`' },
        'Task #1 created successfully: Fix `slugify`',
      ),
      call('Grep', { pattern: '`raw`' }, 'none'),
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
    show(text(`Fix \` then \`\`x\`\` and ${'more words '.repeat(20)}`));
    const line = screen.getByText('x', { selector: 'code' }).closest('button')!;
    expect(line).toHaveTextContent(/Fix ` then x and more words .*…$/);
    expect(line.querySelectorAll('code')).toHaveLength(1);
  });

  it('leaves out a fence’s language, and finds the row by what it shows', () => {
    show(
      text('Run:\n```bash\nnpm test\n```\nthen stop'),
      text('Plain:\n```\nnpm ci\n```'),
      text('Inline ```npm run lint``` too'),
    );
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
    show(
      call('TaskCreate', { subject: 'Write analyze.py' }, 'Task list is full', { state: 'failed' }),
      call('TaskCreate', { description: 'No subject' }, 'ok'),
      call('TaskUpdate', { taskId: 3, status: 'completed' }, 'ok'),
    );
    // A failed create added nothing, and one without a subject has nothing to name.
    expect(row('TaskCreate')).not.toHaveTextContent('Added to-do');
    expect(
      screen.getAllByText('TaskCreate', { selector: 'span' })[1].closest('button'),
    ).not.toHaveTextContent('Added to-do');
    expect(row('TaskUpdate')).toHaveTextContent('To-do #3 → Done');
  });

  it('counts an edit of only a final line break as a change', () => {
    show(call('Edit', { file_path: 'a.txt', old_string: 'a\n', new_string: 'a' }, 'ok'));
    expect(row('Edit')).not.toHaveTextContent('no change');
  });

  it('drops the wrapper tag from an error and says when an edit changed nothing', () => {
    show(
      call(
        'Edit',
        { file_path: 'src/a.ts', old_string: 'same', new_string: 'same' },
        '<tool_use_error>No changes to make: old_string and new_string are exactly the same.</tool_use_error>',
        { state: 'failed' },
      ),
    );
    const edit = row('Edit');
    expect(edit).toHaveTextContent('no change');
    expect(edit).not.toHaveTextContent('+0');
    expect(edit).toHaveTextContent('No changes to make');
    expect(edit).not.toHaveTextContent('<tool_use_error>');
  });

  it('says an assistant step without text made calls, rather than showing nothing', () => {
    show(...answer(1, [call('Bash', { command: 'ls' }, 'a'), call('Read', { path: 'a' }, 'b')]));
    expect(screen.getByRole('button', { name: 'assistantCalled 2 tools' })).toBeInTheDocument();
  });

  it('shows arguments, a result and data that are no text as they were recorded', () => {
    show(
      call('mcp__files__stat', ['a.ts', { line: 3 }], { size: 12, tags: ['x'] }),
      call('mcp__files__list', null, [{ name: 'a.ts' }]),
      happened('error', { code: 7 }, { state: 'failed', output: { reason: 'busy' } }),
    );
    expect(row('mcp__files__stat')).toHaveTextContent(/\["a\.ts",\{"line":3\}\]→.*"size": 12/);
    expect(row('mcp__files__list')).toHaveTextContent(/→.*"name": "a\.ts"/);
    expect(row('error')).toHaveTextContent('{"reason":"busy"}');
    expect(document.body).not.toHaveTextContent('[object Object]');
  });
});

describe('the filter chips', () => {
  it('split every step between the User, Assistant, Tools and Other lanes', () => {
    const attempt = attemptLog([
      ownerMessage('Go'),
      text('On it.'),
      call('Bash', { command: 'ls' }, 'a'),
      happened('sandbox_ready'),
      happened('error', {}, { output: 'warning' }),
    ]);
    const steps = executionSteps(stepsOf([attempt]));
    const { input, model, tools, other } = filterCounts(steps);
    expect({ input, model, tools, other }).toEqual({ input: 1, model: 1, tools: 1, other: 1 });
    expect(steps).toHaveLength(4);
  });

  it('show an Other chip that says what it holds', () => {
    show(text('Hi'));
    const other = screen.getByRole('button', { name: /^Other/ });
    expect(other).toHaveAttribute('title', expect.stringContaining('Run outcomes'));
  });
});

describe('a row’s duration', () => {
  const attempts = [
    attemptLog([
      call('Bash', { command: 'ls' }, 'a', { duration_ms: 2000 }),
      call('Read', { path: 'a' }, 'b', { duration_ms: 350, clock: 'exact' }),
    ]),
  ];
  const durations = () => [...document.querySelectorAll('[data-step-duration]')];

  it('gives way in a narrow list only while the inspector is open', () => {
    render(<Harness attempts={attempts} />);
    expect(durations()[0]).not.toHaveClass('hidden');
    fireEvent.click(row('Bash'));
    for (const duration of durations()) expect(duration).toHaveClass('hidden');
  });

  it('says whether it is the call’s own or the time until its result', () => {
    render(<Harness attempts={attempts} />);
    expect(durations().map((node) => [node.textContent, node.getAttribute('title')])).toEqual([
      ['2s', 'Call to result'],
      ['350ms', 'Duration'],
    ]);
  });
});
