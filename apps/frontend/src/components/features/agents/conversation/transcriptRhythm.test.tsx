// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { EventList, EventRow } from './ChatMessages';
import type { AgentEvent } from '../types';

afterEach(cleanup);

const MESSAGE: AgentEvent = { kind: 'message', text: 'Now running the suite:', attemptNo: 1 };
const CALL: AgentEvent = {
  kind: 'tool_use',
  tool: 'Bash',
  detail: 'npm test',
  input: { command: 'npm test' },
  output: ['Tests passed'],
  resultState: 'received',
  attemptNo: 1,
};

describe('the room a transcript row takes', () => {
  it('offers no Copy on a message between calls, and keeps it under the last', () => {
    const { rerender } = render(<EventRow event={MESSAGE} />);
    expect(screen.getByText('Now running the suite:')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Copy message' })).toBeNull();

    // A turn nothing can be forked from still has its reply to copy.
    rerender(<EventRow event={MESSAGE} endsTurn />);
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument();

    rerender(<EventRow event={MESSAGE} onFork={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Fork from here' })).toBeInTheDocument();
  });

  it('leaves a run’s calls to Step details, and lists them only in Detailed', () => {
    const inspect = vi.fn();
    const props = { events: [CALL], jobId: 'ajob_1', onInspectEvent: inspect };
    const { rerender } = render(<EventList {...props} presentation="standard" />);
    expect(screen.queryByRole('button', { name: /^(Show|Hide) tool call$/ })).toBeNull();
    expect(screen.queryByText('Tests passed')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Inspect / }));
    expect(inspect).toHaveBeenCalledWith(CALL, 'ajob_1');

    rerender(<EventList {...props} presentation="detailed" />);
    expect(screen.getByRole('button', { name: 'Hide tool call' })).toBeVisible();
    expect(screen.getByText('Tests passed')).toBeVisible();
  });

  it('keeps the toggle where a chip has nothing to open', () => {
    render(<EventList events={[CALL]} jobId="ajob_1" presentation="standard" />);
    fireEvent.click(screen.getByRole('button', { name: 'Show tool call' }));
    expect(screen.getByText('Tests passed')).toBeVisible();
  });

  it('draws reasoning as a line in its own ink, swept while the agent reasons', () => {
    const { rerender } = render(
      <EventRow event={{ kind: 'thinking', text: 'Check the parser.', attemptNo: 1 }} />,
    );
    const reasoning = screen.getByLabelText('Agent reasoning');
    expect(reasoning.querySelector('summary')!.className).toContain('text-reasoning');
    expect(reasoning.querySelector('.ui-reasoning-body')).toHaveTextContent('Check the parser.');

    rerender(<EventRow event={{ kind: 'thinking', text: '', attemptNo: 1 }} />);
    expect(screen.getByText('Agent is reasoning')).toHaveClass('ui-reasoning-live');
  });
});
