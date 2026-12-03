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

function renderSwitch(compact = false) {
  const open = vi.fn();
  render(
    <SubagentLinks.Provider
      value={() => ({ activity: { description: 'Review', title: 'Delegate task' }, open })}
    >
      <SubagentSwitch event={DELEGATION} jobId="job" compact={compact} />
    </SubagentLinks.Provider>,
  );
  return open;
}

describe('SubagentSwitch', () => {
  // WCAG 2.5.3: a voice-control user says what they see.
  it('says the words it shows in its name', () => {
    const open = renderSwitch();
    const button = screen.getByRole('button', { name: 'Switch to subagent: Review' });
    expect(button).toHaveTextContent('Switch to subagent');
    expect(button.getAttribute('aria-label')).toContain(button.textContent);

    fireEvent.click(button);
    expect(open).toHaveBeenCalledTimes(1);
  });

  it('names the subagent it switches to beside a compact call', () => {
    renderSwitch(true);
    expect(screen.getByRole('button', { name: 'Switch to subagent: Review' })).toHaveAttribute(
      'title',
      'Switch to this subagent',
    );
  });

  it('offers nothing where the page cannot show the subagent', () => {
    render(<SubagentSwitch event={DELEGATION} jobId="job" />);
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
