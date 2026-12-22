// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { call } from '@/test/storedEvents';
import { Harness } from '@/test/trajectoryHarness';

afterEach(cleanup);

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

  it('looks past closing punctuation for the last line, unless there is nothing else', () => {
    const manifest = '{\n  "name": "demo",\n  "private": true\n}\n';
    const events = [
      ...call(1, 'Bash', { command: 'cat package.json' }, { content: manifest }),
      ...call(2, 'Bash', { command: 'echo "{}"' }, { content: '{\n}\n' }),
    ];
    render(<Harness events={events} />);
    expect(row('Bash')).toHaveTextContent('$ cat package.json→"private": true0ms');
    expect(row('Bash', 1)).toHaveTextContent('$ echo "{}"→}0ms');
  });

  it('reads a change as its file and counts, and a read as its file and lines', () => {
    render(<Harness events={EVENTS} />);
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
