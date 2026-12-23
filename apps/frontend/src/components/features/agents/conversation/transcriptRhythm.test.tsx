// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { EventRow } from './ChatMessages';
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
});
