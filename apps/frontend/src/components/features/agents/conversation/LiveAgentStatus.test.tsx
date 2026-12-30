// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';

import { OUTPUT_LINE_MS } from './LatestOutputLine';
import { LatestOutput, LiveAgentStatus } from './LiveAgentStatus';
import type { AgentJob, LiveNote, LiveTool } from '../types';
import { soleTurnConversationState } from '@/test/conversationState';

function job(overrides: Partial<AgentJob> = {}): AgentJob {
  return {
    id: 'job',
    threadId: 'job',
    turnNo: 1,
    title: 'A turn',
    state: 'running',
    conversationState: soleTurnConversationState(overrides.state ?? 'running'),
    currentAttemptId: 2,
    repo: 'o/r',
    baseSha: 'abc1234',
    branch: 'agent/job',
    runtime: 'codex',
    model: 'model',
    attempts: [],
    events: [],
    diffFiles: [],
    liveNote: 'Waiting for LLM response',
    liveNoteStartedAt: '2026-10-10T12:00:00Z',
    ...overrides,
  };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime('2026-10-10T12:00:58Z');
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('LiveAgentStatus', () => {
  it('retains the complete phase text and exposes it in the status and title', () => {
    const liveNote = 'Waiting for LLM response';
    render(<LiveAgentStatus job={job({ liveNote })} />);

    const status = screen.getByRole('status', { name: 'Agent status' });
    expect(status).toHaveTextContent('Thinking…');
    expect(status).toHaveAttribute('title', 'Thinking…');
    expect(status).toHaveAttribute('aria-live', 'polite');
    expect(status).toHaveAttribute('aria-atomic', 'true');
  });

  it.each<LiveNote>(['Running tool call'])(
    'shows an updating timer beside %s using its recorded start',
    (liveNote) => {
      render(<LiveAgentStatus job={job({ liveNote })} />);
      const status = screen.getByRole('status', { name: 'Agent status' });
      const timer = screen.getByRole('timer', { name: 'Elapsed activity time' });
      expect(status).toHaveTextContent(liveNote);
      expect(timer).toHaveTextContent(/^58s$/);
      expect(status.parentElement).toBe(timer.parentElement);
      // The clock is readable without announcing every tick as a status update.
      expect(timer).toHaveAttribute('aria-live', 'off');

      act(() => vi.advanceTimersByTime(3000));
      expect(timer).toHaveTextContent(/^1m 1s$/);
    },
  );

  it('goes on in hours, with the seconds that no other place says yet', () => {
    render(<LiveAgentStatus job={job()} />);
    act(() => vi.setSystemTime('2026-10-10T13:48:09Z'));
    act(() => vi.advanceTimersByTime(1000));
    expect(screen.getByRole('timer')).toHaveTextContent(/^1h 48m 10s$/);
  });

  it('keeps elapsed time across ordinary job updates and a remount', () => {
    const current = job();
    const { rerender, unmount } = render(<LiveAgentStatus job={current} />);
    act(() => vi.advanceTimersByTime(2000));
    rerender(<LiveAgentStatus job={{ ...current, title: 'Renamed' }} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^1m 0s$/);

    unmount();
    render(<LiveAgentStatus job={current} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^1m 0s$/);
  });

  it('restarts timing when a tool starts and when model waiting resumes', () => {
    const { rerender } = render(<LiveAgentStatus job={job()} />);
    rerender(
      <LiveAgentStatus
        job={job({
          liveNote: 'Running tool call',
          liveNoteStartedAt: '2026-10-10T12:00:58Z',
        })}
      />,
    );
    expect(screen.getByRole('timer')).toHaveTextContent(/^0s$/);
    act(() => vi.advanceTimersByTime(4000));
    expect(screen.getByRole('timer')).toHaveTextContent(/^4s$/);

    rerender(<LiveAgentStatus job={job({ liveNoteStartedAt: '2026-10-10T12:01:02Z' })} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^0s$/);
  });

  it.each([undefined, 'invalid'])('times an undated activity locally for %s', (startedAt) => {
    const current = job({ liveNoteStartedAt: startedAt });
    const { rerender } = render(<LiveAgentStatus job={current} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^0s$/);
    act(() => vi.advanceTimersByTime(2000));
    rerender(<LiveAgentStatus job={{ ...current, title: 'Renamed' }} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^2s$/);

    rerender(<LiveAgentStatus job={{ ...current, currentAttemptId: 3 }} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^0s$/);
    act(() => vi.advanceTimersByTime(1000));
    rerender(<LiveAgentStatus job={{ ...current, id: 'next-job' }} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^0s$/);
  });

  it('never shows negative elapsed time for a future timestamp', () => {
    render(<LiveAgentStatus job={job({ liveNoteStartedAt: '2026-10-10T12:01:00Z' })} />);
    expect(screen.getByRole('timer')).toHaveTextContent(/^0s$/);
    act(() => vi.advanceTimersByTime(3000));
    expect(screen.getByRole('timer')).toHaveTextContent(/^1s$/);
  });

  it.each(['done', 'queued'] as const)(
    'removes the timer and its interval when the job becomes %s',
    (state) => {
      const { rerender } = render(<LiveAgentStatus job={job()} />);
      rerender(<LiveAgentStatus job={job({ state })} />);
      expect(screen.queryByRole('status')).not.toBeInTheDocument();
      expect(screen.queryByRole('timer')).not.toBeInTheDocument();
      expect(vi.getTimerCount()).toBe(0);
    },
  );

  it('removes the timer when live activity settles, even before the job state changes', () => {
    const { rerender } = render(<LiveAgentStatus job={job()} />);
    rerender(<LiveAgentStatus job={job({ liveNote: undefined })} />);
    expect(screen.queryByRole('timer')).not.toBeInTheDocument();
    expect(vi.getTimerCount()).toBe(0);
  });
});

describe('the run’s state on the line', () => {
  it('says what the note cannot: setup, the agent between notes, finishing and stopping', () => {
    const status = () => screen.getByRole('status', { name: 'Agent status' });
    // Before anything is recorded: the sandbox, timed from the run's start.
    const { rerender } = render(
      <LiveAgentStatus
        job={job({ liveNote: undefined, startedAt: '2026-10-10T12:00:40Z' })}
        run="settingUp"
      />,
    );
    expect(status()).toHaveTextContent('Setting up sandbox…');
    expect(screen.getByRole('timer')).toHaveTextContent('18s');

    rerender(<LiveAgentStatus job={job({ liveNote: undefined })} run="thinking" />);
    expect(status()).toHaveTextContent('Thinking…');

    // The agent ended its turn; the run has not ended. Never "Agent finished" here.
    rerender(<LiveAgentStatus job={job({ liveNote: undefined })} run="finishing" />);
    expect(status()).toHaveTextContent('Finishing…');
    expect(screen.getByRole('timer')).toHaveTextContent('0s');

    rerender(<LiveAgentStatus job={job(running({ input: { command: 'ls' } }))} run="stopping" />);
    expect(status()).toHaveTextContent('Stopping…');
    expect(status()).not.toHaveTextContent('ls');
  });

  it('names the CLI that starts, then the wait for its first response, each from its own start', () => {
    const { rerender } = render(
      <LiveAgentStatus
        job={job({ runtime: 'claude-code', liveNote: 'Starting agent' })}
        run="starting"
      />,
    );
    const status = screen.getByRole('status', { name: 'Agent status' });
    expect(status).toHaveTextContent('Starting Claude Code…');
    expect(screen.getByRole('timer')).toHaveTextContent(/^58s$/);
    rerender(
      <LiveAgentStatus
        job={job({
          runtime: 'claude-code',
          liveNote: 'Waiting for first response',
          liveNoteStartedAt: '2026-10-10T12:00:55Z',
        })}
        run="awaitingFirst"
      />,
    );
    expect(status).toHaveTextContent('Waiting for the first response…');
    expect(screen.getByRole('timer')).toHaveTextContent(/^3s$/);
  });

  it('names the call or the note while the agent works', () => {
    render(<LiveAgentStatus job={job(running({ input: { command: 'ls' } }))} run="runningTool" />);
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent('Running ls');
  });

  it('says nothing while the run is queued or once it has ended', () => {
    const { container, rerender } = render(
      <LiveAgentStatus job={job({ state: 'queued', liveNote: undefined })} run="queued" />,
    );
    expect(container).toBeEmptyDOMElement();
    rerender(<LiveAgentStatus job={job({ state: 'needs_review' })} run="done" />);
    expect(container).toBeEmptyDOMElement();
  });
});

/** A call the status names, recorded as started at `at`. */
function running(call: Partial<LiveTool['call']>, output?: string): Partial<AgentJob> {
  return {
    liveNote: 'Running tool call',
    // When the note began: before this call, which started later.
    liveNoteStartedAt: '2026-10-10T12:00:00Z',
    liveTool: {
      call: {
        kind: 'tool_use',
        tool: 'Bash',
        detail: '',
        resultState: 'waiting',
        spanId: '2:7',
        ...call,
      },
      ...(output === undefined ? {} : { output }),
    },
  };
}

describe('the running call', () => {
  it('names the command and times it from the call’s own start', () => {
    const command = 'for i in 1 2 3; do echo $i; sleep 10; done';
    render(
      <LiveAgentStatus
        job={job(running({ spanId: '2:loop', input: { command }, at: '2026-10-10T12:00:46Z' }))}
      />,
    );
    const status = screen.getByRole('status', { name: 'Agent status' });
    expect(status).toHaveTextContent(`Running ${command}`);
    expect(status).toHaveAttribute('title', `Running ${command}`);
    expect(status.querySelector('code')).toHaveTextContent(command);
    // Not since the note began (58s), and not since the page drew it (0s).
    expect(screen.getByRole('timer')).toHaveTextContent(/^12s$/);
  });

  it('names a call that runs no command by its summary, and restarts the timer for the next call', () => {
    const { rerender } = render(
      <LiveAgentStatus
        job={job(
          running({
            spanId: '2:a',
            tool: 'Read',
            input: { file_path: 'src/app.ts' },
            at: '2026-10-10T12:00:50Z',
          }),
        )}
      />,
    );
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent(
      'Running Read: src/app.ts',
    );
    expect(screen.getByRole('timer')).toHaveTextContent(/^8s$/);
    rerender(
      <LiveAgentStatus
        job={job(
          running({ spanId: '2:b', input: { command: 'npm test' }, at: '2026-10-10T12:00:58Z' }),
        )}
      />,
    );
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent(
      'Running npm test',
    );
    expect(screen.getByRole('timer')).toHaveTextContent(/^0s$/);
  });

  it('says the note for a call the transcript does not draw', () => {
    render(<LiveAgentStatus job={job(running({ tool: '', at: '2026-10-10T12:00:50Z' }))} />);
    expect(screen.getByRole('status', { name: 'Agent status' })).toHaveTextContent(
      /^Running tool call$/,
    );
  });

  const outputLine = () => document.querySelector('[data-output-line]') as HTMLElement;
  const make = { spanId: '2:loop', input: { command: 'make' } };

  it('shows the last line of the output outside the announced status, and the lines before in its tooltip', () => {
    render(<LiveAgentStatus job={job(running(make, 'one\ntwo\nthree\nfour\n\n'))} />);
    const output = screen.getByRole('group', { name: 'Latest output' });
    expect(output).toHaveTextContent(/^four$/);
    expect(output).toHaveAttribute('title', 'two\nthree\nfour');
    // Output changes often; only the status line is a live region.
    expect(screen.getByRole('status', { name: 'Agent status' })).not.toContainElement(output);
    expect(output.closest('[aria-live]')).toBeNull();
  });

  it('shows the Trajectory the last three lines in a box of fixed height', () => {
    render(<LatestOutput output={'one\ntwo\nthree\nfour\n'} />);
    const output = screen.getByRole('group', { name: 'Latest output' });
    expect([...output.children].map((line) => line.textContent)).toEqual(['two', 'three', 'four']);
    expect(output).toHaveClass('h-14', 'overflow-hidden');
  });

  it('keeps the line’s place without output, for an agent that reports any', () => {
    const { rerender } = render(<LiveAgentStatus job={job()} />);
    const space = outputLine().className;
    expect(space).toMatch(/(^| )h-4( |$)/);
    expect(outputLine()).toBeEmptyDOMElement();
    expect(outputLine()).toHaveAttribute('aria-hidden', 'true');

    rerender(<LiveAgentStatus job={job(running(make))} />);
    expect(outputLine().className).toBe(space);
    rerender(<LiveAgentStatus job={job(running(make, 'one\n'))} />);
    expect(outputLine()).toHaveTextContent('one');
    expect(outputLine().className).toBe(space);
    rerender(<LiveAgentStatus job={job()} />);
    expect(outputLine()).toBeEmptyDOMElement();

    rerender(<LiveAgentStatus job={job({ runtime: 'claude-code' })} />);
    expect(outputLine()).toBeNull();
  });

  it('shows the first output at once, then the newest a few times a second', () => {
    const { rerender, unmount } = render(<LiveAgentStatus job={job(running(make))} />);
    const print = (output: string) =>
      rerender(<LiveAgentStatus job={job(running(make, output))} />);
    print('tick 1\n');
    expect(outputLine()).toHaveTextContent('tick 1');
    // A steady flow does not put the next one off.
    print('tick 2\n');
    act(() => vi.advanceTimersByTime(OUTPUT_LINE_MS / 2));
    print('tick 3\n');
    expect(outputLine()).toHaveTextContent('tick 1');
    act(() => vi.advanceTimersByTime(OUTPUT_LINE_MS / 2));
    expect(outputLine()).toHaveTextContent('tick 3');
    print('tick 4\n');
    expect(outputLine()).toHaveTextContent('tick 3');
    act(() => vi.advanceTimersByTime(OUTPUT_LINE_MS));
    expect(outputLine()).toHaveTextContent('tick 4');
    print('tick 5\n');
    // The next call starts with nothing of this one's.
    rerender(<LiveAgentStatus job={job(running({ ...make, spanId: '2:next' }))} />);
    expect(outputLine()).toBeEmptyDOMElement();
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('says that output too long to follow shows when the command ends', () => {
    const cut = running(make);
    render(
      <LiveAgentStatus job={job({ ...cut, liveTool: { ...cut.liveTool!, outputCut: true } })} />,
    );
    expect(outputLine()).toHaveTextContent(/^The output shows when the command ends\./);
  });
});

describe('the live note in Chinese', () => {
  it.each<[LiveNote, string]>([
    ['Starting agent', '正在启动 Codex…'],
    ['Waiting for first response', '正在等待首个响应…'],
    ['Running tool call', '正在运行工具调用'],
    ['Summarizing the conversation', '正在总结对话…'],
  ])('says %s in the reader’s language', async (liveNote, words) => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <LiveAgentStatus job={job({ liveNote })} />
      </LocaleProvider>,
    );
    expect(screen.getByText(words)).toBeInTheDocument();
    expect(screen.queryByText(liveNote)).not.toBeInTheDocument();
    localStorage.clear();
  });

  it('says which command runs, and labels its output', async () => {
    await loadDictionary('zh-CN');
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(
      <LocaleProvider>
        <LiveAgentStatus job={job(running({ input: { command: 'npm test' } }, 'ok\n'))} />
      </LocaleProvider>,
    );
    expect(screen.getByRole('status', { name: 'Agent 状态' })).toHaveTextContent(
      '正在运行 npm test',
    );
    expect(screen.getByRole('group', { name: '最新输出' })).toHaveTextContent('ok');
    localStorage.clear();
  });
});
