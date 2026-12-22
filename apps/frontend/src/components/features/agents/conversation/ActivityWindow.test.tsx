// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ActivityWindow } from './ActivityWindow';

afterEach(cleanup);

describe('ActivityWindow', () => {
  it("sets a to-do's description in the secondary ink and its details' labels in the muted one", () => {
    render(
      <ActivityWindow
        kind="todos"
        overview={{
          taskActivity: {
            kind: 'tasks',
            title: 'Tasks',
            tasks: [
              {
                id: '4',
                subject: 'Review the hooks',
                status: 'in_progress',
                description: 'Check that both hooks fire once.',
                owner: 'reviewer',
                blockedBy: ['1'],
                blocks: [],
              },
            ],
          },
          subagents: [],
        }}
        turnNo={1}
        attemptNo={1}
        onClose={() => {}}
        onOpenSubagent={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: /Review the hooks/ }));

    // The description is read; the labels name the values beside them, which
    // are in the foreground ink.
    expect(screen.getByText('Check that both hooks fire once.').closest('div')).toHaveClass(
      'text-secondary',
    );
    expect(screen.getByText('Owner')).toHaveClass('text-muted');
    expect(screen.getByText('reviewer')).toHaveClass('text-foreground');
    expect(screen.getByText('Blocked by')).toHaveClass('text-muted');
  });
});
