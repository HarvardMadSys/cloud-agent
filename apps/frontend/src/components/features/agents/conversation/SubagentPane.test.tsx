// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import type { AgentEvent, AgentJob } from '../types';
import { displayJob } from '@/test/displayJob';
import { useResizablePane } from '../useResizablePane';
import type { TranscriptPresentation } from './transcriptPresentation';
import { buildActivityOverview, type OverviewSubagent } from './activityOverview';
import { SubagentPane } from './SubagentPane';

type ToolUse = Extract<AgentEvent, { kind: 'tool_use' }>;

const launch: ToolUse = {
  kind: 'tool_use',
  tool: 'Agent',
  id: 'toolu_scan',
  detail: 'Scan the repository',
  input: { description: 'Scan the repository', prompt: 'List the dead code.' },
  resultState: 'waiting',
  attemptNo: 1,
};

function subagent(result: Partial<ToolUse> = {}): OverviewSubagent {
  return buildActivityOverview([{ ...launch, ...result }]).subagents[0];
}

const replied: Partial<ToolUse> = { resultState: 'received', output: ['No dead code found.'] };

// The same array throughout, as the transcript cache keeps it while only the main agent's records
// change.
const own: AgentEvent[] = [
  {
    kind: 'tool_use',
    tool: 'Read',
    id: 'toolu_read',
    detail: 'src/app.ts',
    input: { file_path: 'src/app.ts' },
    resultState: 'received',
    output: ['export {};'],
    parentToolUseId: 'toolu_scan',
    attemptNo: 1,
  },
];

function Pane({
  agent,
  events = own,
  job,
  presentation,
}: {
  agent: OverviewSubagent;
  events?: AgentEvent[];
  job?: AgentJob;
  presentation?: TranscriptPresentation;
}) {
  const pane = useResizablePane({
    storageKey: 'test.subagents.width',
    defaultWidth: 420,
    minWidth: 320,
    maxWidth: 1200,
    side: 'end',
  });
  return (
    <SubagentPane
      pane={pane}
      records={[{ agent, events }]}
      job={job}
      presentation={presentation}
      turnNo={1}
      jobId="ajob_1"
      openKey={null}
      onOpen={() => {}}
      onClose={() => {}}
    />
  );
}

/** Gives the box's scroller a height and a scroll position jsdom does not lay out. */
function scrollGeometry(body: HTMLElement) {
  const geometry = { height: 100, top: 0 };
  Object.defineProperty(body, 'clientHeight', { configurable: true, value: 100 });
  Object.defineProperty(body, 'scrollHeight', {
    configurable: true,
    get: () => geometry.height,
  });
  Object.defineProperty(body, 'scrollTop', {
    configurable: true,
    get: () => geometry.top,
    set: (value: number) => {
      geometry.top = value;
    },
  });
  return geometry;
}

describe('SubagentPane', () => {
  afterEach(() => {
    cleanup();
  });

  it('follows a reply that arrives while the subagent’s own records stay the same', () => {
    const { rerender } = render(<Pane agent={subagent()} />);
    expect(screen.getByText('Waiting for the agent’s reply…')).toBeInTheDocument();
    const geometry = scrollGeometry(screen.getByRole('group', { name: 'Subagent activity' }));

    // The reader is at the end, so the reply is brought into view.
    geometry.height = 500;
    rerender(<Pane agent={subagent(replied)} />);
    expect(screen.getByText('No dead code found.')).toBeInTheDocument();
    // The end: the content's height less the 100px that show.
    expect(geometry.top).toBe(400);
  });

  it('leaves a reader who scrolled up where they are when the reply arrives', () => {
    const { rerender } = render(<Pane agent={subagent()} />);
    const body = screen.getByRole('group', { name: 'Subagent activity' });
    const geometry = scrollGeometry(body);
    geometry.height = 400;
    geometry.top = 100;
    fireEvent.scroll(body);

    geometry.height = 800;
    rerender(<Pane agent={subagent(replied)} />);
    expect(screen.getByText('No dead code found.')).toBeInTheDocument();
    expect(geometry.top).toBe(100);
  });

  it('leaves room beside the steps for their ground, so the box does not scroll sideways', () => {
    render(<Pane agent={subagent(replied)} />);
    // jsdom lays nothing out, so this reads the widths that the classes give.
    const widest = (element: Element, spacing: RegExp) =>
      Math.max(...[...element.className.matchAll(spacing)].map(([, size]) => Number(size)));
    const body = screen.getByRole('group', { name: 'Subagent activity' });
    const ground = body.querySelector('[data-step-group]')!;
    const reach = widest(ground, /(?:^|[\s:])-mx-([\d.]+)/g);
    expect(reach).toBeGreaterThan(0);
    expect(widest(body, /(?:^|[\s:])px-([\d.]+)/g)).toBeGreaterThanOrEqual(reach);
  });

  it('says in Compact what a running subagent does, as far as its records tell', () => {
    const job = displayJob({ id: 'ajob_1', state: 'running' });
    const pending = { ...own[0], id: 'toolu_next', resultState: 'waiting', output: undefined };
    const line = () => screen.getByRole('button', { name: /step|Read/ });
    const compact = (props: Partial<Parameters<typeof Pane>[0]>) => (
      <Pane agent={subagent()} job={job} presentation="compact" {...props} />
    );
    const { rerender } = render(compact({ events: [...own, pending as ToolUse] }));
    expect(line()).toHaveTextContent(/^Read app\.ts, after 1 step$/);
    // Between calls: that it runs, and not what it does.
    rerender(compact({}));
    expect(line()).toHaveTextContent(/^Running, after 1 step$/);

    rerender(compact({ agent: subagent(replied) }));
    expect(line()).toHaveTextContent(/^1 step$/);
    // It ended without a result for its last call.
    rerender(compact({ agent: subagent(replied), events: [...own, pending as ToolUse] }));
    expect(line()).toHaveTextContent(/^2 steps$/);
    // The state recorded in a run that is over, or in another turn, is past.
    rerender(compact({ job: { ...job, state: 'done' } }));
    expect(line()).toHaveTextContent(/^1 step$/);
    rerender(compact({ job: { ...job, id: 'ajob_2' } }));
    expect(line()).toHaveTextContent(/^1 step$/);
    // One main conversation, one region that reads out: not here.
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('shows how long a subagent took, and never how long its launch took', () => {
    const { rerender } = render(<Pane agent={subagent({ ...replied, durationMs: 42_000 })} />);
    expect(screen.getByText('42s')).toBeInTheDocument();

    const background: Partial<ToolUse> = {
      input: { description: 'Scan the repository', run_in_background: true },
      resultState: 'received',
      output: ['Async agent launched successfully.'],
      structuredOutput: { status: 'async_launched', agentId: 'a0bc416394' },
      durationMs: 237,
    };
    rerender(<Pane agent={subagent(background)} />);
    expect(screen.queryByText('237ms')).toBeNull();
    rerender(
      <Pane
        agent={subagent({ ...background, backgroundEnd: 'completed', backgroundMs: 76_000 })}
      />,
    );
    expect(screen.getByText('1m 16s')).toBeInTheDocument();

    // Codex records no end of its own for the agent it started.
    rerender(
      <Pane
        agent={subagent({
          tool: 'spawn_agent',
          resultState: 'received',
          output: ['{"agent_id":"be"}'],
          durationMs: 237,
        })}
      />,
    );
    expect(screen.queryByText('237ms')).toBeNull();
  });
});
