// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { event } from '@/test/storedEvents';

import { ToolStepDetails } from './ToolStepDetails';
import { buildTrajectorySteps } from './trajectorySteps';

afterEach(cleanup);

function summary(name: string, input: unknown, result?: Record<string, unknown>) {
  const events = [
    event({ id: 1, event_type: 'tool_use', payload: { id: 't1', name, input } }),
    ...(result
      ? [event({ id: 2, event_type: 'tool_result', payload: { tool_use_id: 't1', ...result } })]
      : []),
  ];
  const step = buildTrajectorySteps(events).find((candidate) => candidate.kind === 'tool')!;
  render(<ToolStepDetails step={step} tab="summary" onSelectTab={vi.fn()} />);
}

function section(name: string): HTMLElement {
  return screen.getByRole('region', { name });
}

function resultPreview(): HTMLElement {
  return screen.getByRole('heading', { level: 4, name: 'Result' }).closest('section')!;
}

const LONG_OUTPUT = Array.from({ length: 30 }, (_, n) => `line ${n + 1}`).join('\n');

describe('the Summary of a common call', () => {
  it('reads a failed Claude Code command: description, command, exit code, end of output', () => {
    summary(
      'Bash',
      { command: 'npm test', description: 'Run the unit tests' },
      { content: `Exit code 1\n${LONG_OUTPUT}`, is_error: true },
    );
    const command = section('Command');
    expect(within(command).getByRole('heading', { name: 'Run the unit tests' })).toBeVisible();
    expect(within(command).getByText('npm test')).toBeVisible();
    expect(within(command).getByText('Exit code 1')).toBeVisible();
    // The preview is the end of the output, which says how the command went.
    // The exit code line is the badge's, so the output starts after it.
    const preview = resultPreview();
    expect(preview).toHaveTextContent('End of outputlast 12 of 30 lines');
    expect(preview.querySelector('pre')!.textContent).toBe(
      Array.from({ length: 12 }, (_, n) => `line ${n + 19}`).join('\n'),
    );
  });

  it('does not repeat the exit code its badge shows as the output', () => {
    summary('Bash', { command: 'false' }, { content: 'Exit code 1\nboom', is_error: true });
    expect(within(section('Command')).getByText('Exit code 1')).toBeVisible();
    expect(resultPreview().querySelector('pre')!.textContent).toBe('boom');
    cleanup();
    summary('Bash', { command: 'false' }, { content: 'Exit code 1', is_error: true });
    expect(resultPreview()).not.toHaveTextContent('End of output');
    expect(resultPreview()).toHaveTextContent('Exit code 1');
  });

  it('reads the end of stderr when a failed command’s runtime recorded it apart', () => {
    summary(
      'Bash',
      { command: 'make' },
      {
        content: 'Exit code 2\nbuilding\nmake: *** [all] Error 2',
        is_error: true,
        structured_output: { stdout: 'building\n', stderr: 'make: *** [all] Error 2\n' },
      },
    );
    expect(resultPreview()).toHaveTextContent('End of stderrmake: *** [all] Error 2');
    expect(resultPreview()).not.toHaveTextContent('building');
  });

  it('reads Codex’s recorded exit code, and claims none where a result states none', () => {
    summary('commandExecution', 'cargo build', { content: 'error', exit_code: 101 });
    expect(within(section('Command')).getByText('Exit code 101')).toBeVisible();
    cleanup();
    summary('Bash', { command: 'ls' }, { content: 'a.ts' });
    expect(section('Command')).not.toHaveTextContent('Exit code');
    expect(resultPreview()).toHaveTextContent('End of outputa.ts');
  });

  it('reads an edit as its file, counts and diff', () => {
    summary(
      'Edit',
      { file_path: 'src/app.ts', old_string: 'a\nb', new_string: 'a\nc' },
      { content: 'updated' },
    );
    const change = section('File change');
    expect(change).toHaveTextContent('src/app.ts+1 −1');
    const diff = within(change).getByRole('group', { name: 'Change to src/app.ts' });
    expect(diff.textContent).toBe(' aRemoved: -bAdded: +c');
    expect(within(diff).getByText('Removed:')).toHaveClass('sr-only');
  });

  it('reads a read as its file and lines, and leaves any other call to its payload', () => {
    summary('Read', { file_path: 'src/app.ts', offset: 5, limit: 10 }, { content: 'x' });
    expect(section('File read')).toHaveTextContent('src/app.tslines 5–14');
    cleanup();
    summary('Grep', { pattern: 'TODO' }, { content: 'a.ts' });
    expect(screen.queryByRole('region', { name: /Command|File/ })).not.toBeInTheDocument();
    expect(resultPreview()).not.toHaveTextContent('End of output');
  });
});
