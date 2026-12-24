// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import type { ComponentProps, ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { LiveTool } from '../../trajectory/agentLiveStatus';
import type { ToolUseEvent } from '../../types';
import { OUTPUT_LINE_MS } from '../LatestOutputLine';
import { RowDisclosureProvider } from './rowDisclosure';
import { StepRow } from './StepRow';
import { readStep, type StepReading } from './stepReading';
import type { StepChatRow } from './types';

vi.mock('./stepReading', () => ({ readStep: vi.fn() }));

const jobId = 'ajob_1';

function call(change: Partial<ToolUseEvent> = {}): ToolUseEvent {
  return {
    kind: 'tool_use',
    tool: 'Bash',
    detail: 'npm test',
    input: { command: 'npm test' },
    output: ['7 passed'],
    resultState: 'received',
    id: 'call_1',
    sourceEventId: 1,
    ...change,
  };
}

const RUNNING = call({ output: undefined, resultState: 'waiting', at: '2026-12-22T10:00:00Z' });

function rowOf(...events: ToolUseEvent[]): StepChatRow {
  const calls = events.map((event, index) => ({ event, blockKey: `block:${index}` }));
  return { kind: 'step', key: 'row:1', anchors: calls.map(({ blockKey }) => blockKey), calls };
}

const READING: StepReading = {
  title: 'Run the tests',
  result: '7 passed',
  failed: false,
  running: false,
  icon: 'command',
  summary: 'Bash: npm test',
  durationMs: 1_500,
};

function read(change: Partial<StepReading>) {
  vi.mocked(readStep).mockReturnValue({ ...READING, ...change });
}

type Props = Partial<ComponentProps<typeof StepRow>>;

const step = (props: Props = {}) => (
  <StepRow row={rowOf(call())} openByDefault={false} jobId={jobId} {...props} />
);
const toggle = () => screen.getByRole('button', { name: /^(Call failed)?\s*Run the tests/ });
const result = () => document.querySelector('[data-step-result]');

beforeEach(() => read({}));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe('StepRow', () => {
  it('says what the step did, how it came out and how long it took in one toggle', () => {
    render(step());
    expect(toggle()).toHaveTextContent('Run the tests7 passed1.5s');
    expect(toggle()).toHaveAttribute('title', 'Bash: npm test');
  });

  it('leaves out a time under a second', () => {
    read({ durationMs: 900 });
    render(step());
    expect(toggle()).toHaveTextContent(/^Run the tests7 passed$/);
  });

  it('draws its evidence only while open, in the region its toggle names', () => {
    render(step());
    const region = document.getElementById(toggle().getAttribute('aria-controls')!)!;
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    expect(region).not.toBeVisible();
    expect(region).toBeEmptyDOMElement();

    fireEvent.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(region).toBeVisible();
    expect(region).toBe(screen.getByRole('group', { name: 'Details of Run the tests' }));
    expect(region).toHaveTextContent('$ npm test');
    expect(region).toHaveClass('ui-arrive');
  });

  it('starts open where the level opens it, without an entrance', () => {
    render(step({ openByDefault: true }));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('group', { name: 'Details of Run the tests' })).not.toHaveClass(
      'ui-arrive',
    );
  });

  it('keeps what the reader chose when the level changes and the row is drawn again', () => {
    const page = (children: ReactNode) => <RowDisclosureProvider>{children}</RowDisclosureProvider>;
    const { rerender } = render(page(step()));
    fireEvent.click(toggle());
    rerender(page(step({ openByDefault: true })));
    fireEvent.click(toggle());
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    rerender(page(null));
    rerender(page(step({ openByDefault: true })));
    expect(toggle()).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(toggle());
    rerender(page(null));
    rerender(page(step()));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  it('follows the level until the reader chooses', () => {
    const { rerender } = render(step());
    rerender(step({ openByDefault: true }));
    expect(toggle()).toHaveAttribute('aria-expanded', 'true');
  });

  it('says in words, a mark and red that a step failed, and nothing of the kind otherwise', () => {
    const { rerender } = render(step());
    expect(screen.queryByText('Call failed')).toBeNull();
    expect(result()).not.toHaveClass('text-status-error');

    read({ failed: true, result: '5 failed, 1 passed' });
    rerender(step({ row: rowOf(call({ resultState: 'failed', outputIsError: true })) }));
    expect(toggle()).toHaveAccessibleName(/Call failed.*Run the tests.*5 failed, 1 passed/);
    expect(document.querySelector('[data-outcome="failed"]')).not.toBeNull();
    expect(result()).toHaveClass('text-status-error');
  });

  it('keeps its actions outside its toggle, and nests no control in another', () => {
    render(
      step({
        openByDefault: true,
        onInspectEvent: vi.fn(),
        actions: <button type="button">Open agent</button>,
      }),
    );
    expect(toggle()).not.toContainElement(screen.getByRole('button', { name: 'Open agent' }));
    expect(document.querySelector('button button, button a, summary button')).toBeNull();
  });

  it('lays the anchors of the other events it stands for over its own', () => {
    const { container } = render(step({ row: rowOf(call(), call({ sourceEventId: 2 })) }));
    const row = container.firstElementChild!;
    expect(row).toHaveAttribute('data-block-key', 'block:0');
    const other = row.querySelector(':scope > [data-block-key="block:1"]');
    expect(other).toHaveAttribute('aria-hidden', 'true');
    expect(other).toHaveClass('absolute', 'inset-0');
  });

  it('is not drawn again for a list built anew from the same calls', () => {
    const event = call();
    const onInspectEvent = vi.fn();
    const actions = () => <span>Agent</span>;
    const { rerender } = render(step({ row: rowOf(event), onInspectEvent, actions: actions() }));
    const drawn = vi.mocked(readStep).mock.calls.length;
    rerender(step({ row: rowOf(event), onInspectEvent, actions: actions() }));
    expect(readStep).toHaveBeenCalledTimes(drawn);
    rerender(step({ row: rowOf(call()), onInspectEvent, actions: actions() }));
    expect(vi.mocked(readStep).mock.calls.length).toBeGreaterThan(drawn);
  });
});

describe('a running step', () => {
  const live = (output?: string, change: Partial<LiveTool> = {}): LiveTool => ({
    call: RUNNING,
    output,
    ...change,
  });
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime('2026-12-22T10:01:05Z');
    read({ running: true, result: undefined, durationMs: undefined });
  });

  it('pulses in place of its icon and counts from the recorded start', () => {
    render(step({ row: rowOf(RUNNING) }));
    expect(document.querySelector('[data-running]')).not.toBeNull();
    expect(document.querySelector('[data-tool-kind]')).toBeNull();
    expect(result()).toHaveTextContent('Running');
    expect(toggle()).toHaveTextContent('1m 5s');
  });

  it('shows the latest line it printed, in one line of the same height, at a readable pace', () => {
    const row = rowOf(RUNNING);
    const { rerender } = render(step({ row, liveTool: live() }));
    const waiting = result()!.className;
    rerender(step({ row, liveTool: live('collecting\n') }));
    expect(result()).toHaveTextContent('collecting');
    rerender(step({ row, liveTool: live('collecting\ntest_a passed\n') }));
    expect(result()).toHaveTextContent('collecting');
    act(() => vi.advanceTimersByTime(OUTPUT_LINE_MS));
    expect(result()).toHaveTextContent('test_a passed');
    expect(result()!.className).toBe(waiting);
    expect(result()).toHaveClass('truncate');
    // Its name says that it runs, not each line.
    expect(toggle()).toHaveAccessibleName(/^Run the tests\s*Running$/);
  });

  it('says so when its output is too long to follow', () => {
    render(step({ row: rowOf(RUNNING), liveTool: live('x', { outputCut: true }) }));
    expect(result()).toHaveTextContent('The output shows when the command ends.');
  });

  it('says in its evidence that the result is still to come', () => {
    render(step({ row: rowOf(RUNNING), openByDefault: true }));
    const evidence = screen.getByRole('group', { name: 'Details of Run the tests' });
    expect(within(evidence).getByText(/^Still running\./)).toBeVisible();
  });
});
