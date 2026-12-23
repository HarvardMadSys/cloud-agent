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
        state="done"
        events={[background('toolu_loop', 'bq7m2x4k1', LOOP, PATH), ANSWER]}
        onOpenTerminal={onOpenTerminal}
      />,
    );
    const region = screen.getByRole('region', { name: 'Commands started in the background' });
    expect(within(region).getByText('1 command started in the background')).toBeInTheDocument();
    expect(within(region).getByText(LOOP)).toHaveAttribute('title', LOOP);
    expect(within(region).getByText(`Output: ${PATH}`)).toBeInTheDocument();
    // Two sentences: the Open terminal button says where to look further.
    expect(within(region).getByText(/^The sandbox stopped/)).toHaveTextContent(
      /^The sandbox stopped it when the turn ended\. Only the agent can read its output file\.$/,
    );
    // Never that it may run on: the turn's end reaps every process the turn left.
    expect(region).not.toHaveTextContent(/running|still runs/);
    fireEvent.click(within(region).getByRole('button', { name: 'Open terminal' }));
    expect(onOpenTerminal).toHaveBeenCalledOnce();
  });

  it('shows nothing while the turn runs, or when nothing was left in the background', () => {
    const events = [background('toolu_loop', 'b1', LOOP, PATH)];
    const { container, rerender } = render(
      <TurnBackgroundCommands state="running" events={events} onOpenTerminal={vi.fn()} />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(
      <TurnBackgroundCommands
        state="done"
        events={[{ ...events[0], backgroundEnd: 'completed' } as AgentEvent, ANSWER]}
        onOpenTerminal={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('counts several commands and names the first three', () => {
    render(
      <TurnBackgroundCommands
        state="cancelled"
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
    expect(within(region).getByText(/^The sandbox stopped/)).toHaveTextContent(
      /^The sandbox stopped them when the turn ended\.$/,
    );
    // No output file was named, so there is none to ask about.
    expect(region).not.toHaveTextContent('output file');
  });

  it('speaks Chinese', () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <TurnBackgroundCommands
          state="done"
          events={[background('toolu_loop', 'bq7m2x4k1', LOOP, PATH)]}
          onOpenTerminal={vi.fn()}
        />
      </LocaleProvider>,
    );
    const region = screen.getByRole('region', { name: '在后台启动的命令' });
    expect(within(region).getByText('1 条命令已在后台启动')).toBeInTheDocument();
    expect(within(region).getByText(`输出：${PATH}`)).toBeInTheDocument();
    expect(within(region).getByText(/^这一轮结束时/)).toHaveTextContent(
      /^这一轮结束时，沙箱停止了它。 输出文件只有 Agent 能读取。$/,
    );
    expect(within(region).getByRole('button', { name: '打开终端' })).toBeInTheDocument();
  });
});
