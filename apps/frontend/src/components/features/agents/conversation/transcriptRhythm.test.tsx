// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { EventRow } from './ChatMessages';
import { TurnActionRow } from './TurnActionRow';
import { TurnSection } from './TurnSection';
import type { AgentEvent } from '../types';

afterEach(cleanup);

const MESSAGE: AgentEvent = { kind: 'message', text: 'Now running the suite:', attemptNo: 1 };
describe('a message’s own actions', () => {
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

  it('draws a reply’s actions in its turn’s last row, which takes no room without any', () => {
    const turn = (rows: ReactNode) => (
      <TurnSection
        displayNo={1}
        opening={null}
        rows={rows}
        end={<TurnActionRow jobId="ajob_1" />}
      />
    );
    const { container, rerender } = render(turn(<EventRow event={MESSAGE} blockKey="reply" />));
    const row = container.querySelector('[data-block-key="ajob_1:footer"]')!;
    expect(row).toHaveClass('[&:not(:has(button,a,section))]:hidden');
    expect(screen.queryByRole('button')).toBeNull();

    rerender(turn(<EventRow event={MESSAGE} blockKey="reply" endsTurn onFork={vi.fn()} />));
    const actions = screen.getAllByRole('button');
    expect(actions.map((action) => action.getAttribute('aria-label'))).toEqual([
      'Copy message',
      'Fork from here',
    ]);
    for (const action of actions) expect(row).toContainElement(action);
  });
});
