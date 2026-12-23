// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { displayJob } from '@/test/displayJob';
import { buildActivityOverview } from './activityOverview';
import { SubagentConversation } from './SubagentConversation';
import type { AgentEvent } from '../types';

const agent = buildActivityOverview([
  {
    kind: 'tool_use',
    tool: 'Agent',
    id: 'toolu_scan',
    detail: 'Scan the repository',
    input: { description: 'Scan the repository', prompt: 'List the dead code.' },
    resultState: 'waiting',
    attemptNo: 1,
  },
]).subagents[0];

function messages(count: number): AgentEvent[] {
  return Array.from({ length: count }, (_, index) => ({
    kind: 'message',
    text: `Finding ${index + 1}`,
    attemptNo: 1,
  }));
}

function View({ events }: { events: AgentEvent[] }) {
  return (
    <div role="region" aria-label="Task progress">
      <SubagentConversation agent={agent} events={events} jobId="ajob_1" onBack={() => {}} />
    </div>
  );
}

afterEach(cleanup);

describe('SubagentConversation', () => {
  it('offers Copy on its last message, once the subagent has ended', () => {
    const { rerender } = render(<View events={messages(3)} />);
    const activity = () => within(screen.getByLabelText('Subagent activity'));
    expect(activity().queryByRole('button', { name: 'Copy message' })).toBeNull();

    const ended = { ...agent, reply: { state: 'received' as const, text: 'Finding 3' } };
    rerender(
      <SubagentConversation agent={ended} events={messages(3)} jobId="ajob_1" onBack={() => {}} />,
    );
    const copy = activity().getByRole('button', { name: 'Copy message' });
    expect(copy.closest('[data-block-key]')).toHaveTextContent('Finding 3');
  });

  it('follows new records only while the reader is at the end', () => {
    const { rerender } = render(<View events={messages(1)} />);
    const region = screen.getByRole('region', { name: 'Task progress' });
    const geometry = { height: 100, top: 0 };
    Object.defineProperty(region, 'clientHeight', { configurable: true, value: 100 });
    Object.defineProperty(region, 'scrollHeight', {
      configurable: true,
      get: () => geometry.height,
    });
    Object.defineProperty(region, 'scrollTop', {
      configurable: true,
      get: () => geometry.top,
      set: (value: number) => {
        geometry.top = value;
      },
    });

    // Everything fit on screen, so the reader was at the end: follow.
    geometry.height = 500;
    rerender(<View events={messages(2)} />);
    // The end: the content's height less the 100px that show.
    expect(geometry.top).toBe(400);

    // The reader scrolls up to read; new records leave them there.
    geometry.top = 100;
    fireEvent.scroll(region);
    geometry.height = 800;
    rerender(<View events={messages(3)} />);
    expect(geometry.top).toBe(100);

    // Back at the end, the view follows again.
    geometry.top = 700;
    fireEvent.scroll(region);
    geometry.height = 900;
    rerender(<View events={messages(4)} />);
    expect(geometry.top).toBe(800);
    expect(screen.getByText('Finding 4')).toBeInTheDocument();
  });

  it('says in Compact that the subagent runs, only while it does', () => {
    const job = displayJob({ id: 'ajob_1', state: 'running' });
    const read: AgentEvent = {
      kind: 'tool_use',
      tool: 'Read',
      id: 'toolu_read',
      detail: 'src/app.ts',
      input: { file_path: 'src/app.ts' },
      resultState: 'waiting',
      attemptNo: 1,
    };
    const view = (shown: typeof job) => (
      <SubagentConversation
        agent={agent}
        events={[read]}
        job={shown}
        jobId="ajob_1"
        presentation="compact"
        onBack={() => {}}
      />
    );
    const { rerender } = render(view(job));
    expect(screen.getByRole('button', { name: 'Read app.ts' })).toBeVisible();
    expect(screen.getByRole('timer')).toBeVisible();
    rerender(view({ ...job, state: 'done' }));
    expect(screen.getByRole('button', { name: '1 step' })).toBeVisible();
    expect(screen.queryByRole('timer')).toBeNull();
  });

  it('shows how long a background subagent took, not its launch', () => {
    const background = {
      ...agent,
      reply: { state: 'background' as const },
      sourceEvent: { ...agent.sourceEvent, durationMs: 237 },
    };
    const view = (shown: typeof background) => (
      <SubagentConversation agent={shown} events={[]} jobId="ajob_1" onBack={() => {}} />
    );
    const { rerender } = render(view(background));
    expect(screen.queryByText('237ms')).toBeNull();
    rerender(
      view({ ...background, sourceEvent: { ...background.sourceEvent, backgroundMs: 76_000 } }),
    );
    expect(screen.getByText('1m 16s')).toBeInTheDocument();
  });
});
