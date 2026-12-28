// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it } from 'vitest';

import { ActivityWindow } from './ActivityWindow';
import { DeferredActivityList } from './DeferredActivityList';

beforeAll(() => DeferredActivityList.load());

afterEach(cleanup);

describe('ActivityWindow', () => {
  it("sets a to-do's description and its details' labels in the secondary ink, and their values in the foreground one", () => {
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
    expect(screen.getByText('Owner')).toHaveClass('text-secondary');
    expect(screen.getByText('reviewer')).toHaveClass('text-foreground');
    expect(screen.getByText('Blocked by')).toHaveClass('text-secondary');
  });

  it('says a turn without to-dos has none, in the secondary ink, with no list', () => {
    render(
      <ActivityWindow
        kind="todos"
        overview={{ subagents: [] }}
        turnNo={2}
        attemptNo={1}
        onClose={() => {}}
        onOpenSubagent={() => {}}
      />,
    );

    expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent('To-dos');
    expect(screen.getByText('The agent has not listed any to-dos in this run.')).toHaveClass(
      'text-secondary',
    );
    expect(screen.getByText('0 of 0')).toBeInTheDocument();
    expect(screen.queryByRole('listitem')).toBeNull();
  });

  it('shows nothing for a turn without subagents', () => {
    const { container } = render(
      <ActivityWindow
        kind="subagents"
        overview={{ subagents: [] }}
        turnNo={2}
        attemptNo={1}
        onClose={() => {}}
        onOpenSubagent={() => {}}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });
});
