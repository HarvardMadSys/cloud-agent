// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import type { AgentEvent } from '../types';
import { TurnBackgroundCommands } from './TurnBackgroundCommands';

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
afterEach(() => {
  cleanup();
  localStorage.clear();
});

const LOOP = 'for i in $(seq 1 20); do echo "tick $i"; sleep 30; done';
const PATH = '/tmp/claude-11001/-workspace/7c1d2e9a/tasks/bq7m2x4k1.output';

/** A folded `Bash` call that Claude Code ran in the background. */
function background(id: string, taskId: string, command: string, outputPath?: string): AgentEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    id,
    detail: command,
    input: { command, run_in_background: true },
    output: [`Command running in background with ID: ${taskId}.`],
    structuredOutput: {
      backgroundTaskId: taskId,
      ...(outputPath ? { backgroundOutputPath: outputPath } : {}),
    },
    resultState: 'received',
  };
}

const ANSWER: AgentEvent = { kind: 'message', text: "I'll say done when it finishes." };

describe('commands a turn left in the background', () => {
  it('says what the records prove, where the output went, and opens the Terminal', () => {
    const onOpenTerminal = vi.fn();
    render(
      <TurnBackgroundCommands
        job={{ state: 'done' }}
        events={[background('toolu_loop', 'bq7m2x4k1', LOOP, PATH), ANSWER]}
        onOpenTerminal={onOpenTerminal}
      />,
    );
    const region = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(within(region).getByText('1 command started in the background')).toBeInTheDocument();
    expect(within(region).getByText(LOOP)).toHaveAttribute('title', LOOP);
    expect(within(region).getByText(`Output: ${PATH}`)).toBeInTheDocument();
    // Two sentences: the Open terminal button says where to look further.
    expect(within(region).getByText(/^This run recorded no end/)).toHaveTextContent(
      /^This run recorded no end for it, so it may still be running\. Only the agent can read its output file\.$/,
    );
    // Never that it runs: the platform does not watch the process.
    expect(region).not.toHaveTextContent(/is running|still runs/);
    fireEvent.click(within(region).getByRole('button', { name: 'Open terminal' }));
    expect(onOpenTerminal).toHaveBeenCalledOnce();
  });

  it('shows nothing while the turn runs, or when nothing was left in the background', () => {
    const events = [background('toolu_loop', 'b1', LOOP, PATH)];
    const { container, rerender } = render(
      <TurnBackgroundCommands
        job={{ state: 'running' }}
        events={events}
        onOpenTerminal={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(
      <TurnBackgroundCommands
        job={{ state: 'done' }}
        events={[{ ...events[0], backgroundEnd: 'completed' } as AgentEvent, ANSWER]}
        onOpenTerminal={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('counts several commands and names the first three', () => {
    render(
      <TurnBackgroundCommands
        job={{ state: 'failed' }}
        events={['a', 'b', 'c', 'd'].map((name) =>
          background(`toolu_${name}`, `b_${name}`, `./serve ${name}`),
        )}
        onOpenTerminal={vi.fn()}
      />,
    );
    const region = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(within(region).getByText('4 commands started in the background')).toBeInTheDocument();
    expect(within(region).getAllByRole('listitem')).toHaveLength(3);
    expect(within(region).getByText('1 more')).toBeInTheDocument();
    expect(within(region).getByText(/^This run recorded no end/)).toHaveTextContent(
      /^This run recorded no end for them, so they may still be running\.$/,
    );
    // No output file was named, so there is none to ask about.
    expect(region).not.toHaveTextContent('output file');
  });

  it.each([
    [
      'the run was stopped',
      { state: 'cancelled' },
      'It ended when the run was stopped.',
      'They ended when the run was stopped.',
    ],
    [
      'the sandbox stopped',
      { state: 'done', residentState: 'stopped', nativeState: 'ready', contextStatus: 'live' },
      'It is no longer running, because the sandbox has stopped.',
      'They are no longer running, because the sandbox has stopped.',
    ],
    [
      'the task was archived',
      {
        state: 'done',
        residentState: 'live',
        nativeState: 'ready',
        archivedAt: '2026-12-23T22:00:00Z',
      },
      'Archiving a task stops its background commands.',
      'Archiving a task stops its background commands.',
    ],
  ] as const)('says that they ended when %s', (_when, job, one, other) => {
    const events = [background('toolu_a', 'b1', LOOP), background('toolu_b', 'b2', './serve')];
    const { rerender } = render(
      <TurnBackgroundCommands job={job} events={events.slice(0, 1)} onOpenTerminal={vi.fn()} />,
    );
    const region = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(within(region).getByText(one)).toBeInTheDocument();
    // The command and its actions stay: only what is known of it changed.
    expect(within(region).getByText(LOOP)).toBeInTheDocument();
    rerender(<TurnBackgroundCommands job={job} events={events} onOpenTerminal={vi.fn()} />);
    expect(within(region).getByText(other)).toBeInTheDocument();
    expect(region).not.toHaveTextContent('may still be running');
  });

  // A command can outlive the agent process that started it, which is all these states tell of.
  it.each([
    ['its process is live', { residentState: 'live', nativeState: 'ready' }],
    ['the process is restarting', { residentState: 'restarting', nativeState: 'ready' }],
    ['the session was lost', { residentState: 'lost', nativeState: 'lost' }],
    ['Stop lost the session', { state: 'cancelled', nativeState: 'lost', contextStatus: 'lost' }],
  ] as const)('says that one may still be running when %s', (_when, job) => {
    render(
      <TurnBackgroundCommands
        job={{ state: 'done', ...job }}
        events={[background('toolu_loop', 'b1', LOOP)]}
        onOpenTerminal={vi.fn()}
      />,
    );
    expect(screen.getByText(/so it may still be running/)).toBeInTheDocument();
  });

  it('speaks Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <TurnBackgroundCommands
          job={{ state: 'done' }}
          events={[background('toolu_loop', 'bq7m2x4k1', LOOP, PATH)]}
          onOpenTerminal={vi.fn()}
        />
      </LocaleProvider>,
    );
    const region = screen.getByRole('region', { name: '在后台启动的命令' });
    expect(within(region).getByText('1 条命令已在后台启动')).toBeInTheDocument();
    expect(within(region).getByText(`输出：${PATH}`)).toBeInTheDocument();
    expect(within(region).getByText(/^这次运行/)).toHaveTextContent(
      /^这次运行没有记录它结束，它可能仍在运行。 输出文件只有 Agent 能读取。$/,
    );
    expect(within(region).getByRole('button', { name: '打开终端' })).toBeInTheDocument();
  });
});
