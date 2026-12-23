// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { AgentEvent } from '../types';
import { SubagentLinks, SubagentSwitch } from './SubagentSwitch';

afterEach(cleanup);

const DELEGATION: Extract<AgentEvent, { kind: 'tool_use' }> = {
  kind: 'tool_use',
  tool: 'Task',
  detail: 'Review',
  input: { description: 'Review', prompt: 'Check the tests.' },
};

function renderSwitch() {
  const open = vi.fn();
  render(
    <SubagentLinks.Provider
      value={() => ({ activity: { description: 'Review', title: 'Delegate task' }, open })}
    >
      <SubagentSwitch event={DELEGATION} jobId="job" />
    </SubagentLinks.Provider>,
  );
  return open;
}

describe('SubagentSwitch', () => {
  it('names the subagent it switches to', () => {
    const open = renderSwitch();
    const button = screen.getByRole('button', { name: 'Switch to subagent: Review' });
    expect(button).toHaveAttribute('title', 'Switch to this subagent');

    fireEvent.click(button);
    expect(open).toHaveBeenCalledTimes(1);
  });

  it('offers nothing where the page cannot show the subagent', () => {
    render(<SubagentSwitch event={DELEGATION} jobId="job" />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
