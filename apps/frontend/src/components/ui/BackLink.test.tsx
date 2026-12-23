// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { BackLink } from './BackLink';

afterEach(cleanup);

describe('a way back', () => {
  it('links to the page above', () => {
    render(<BackLink href="/admin/sandboxes">All sandboxes</BackLink>);
    expect(screen.getByRole('link', { name: 'All sandboxes' })).toHaveAttribute(
      'href',
      '/admin/sandboxes',
    );
  });

  it('is a button where the view it goes back to has no address', () => {
    const back = vi.fn();
    render(<BackLink onClick={back}>Overview</BackLink>);
    fireEvent.click(screen.getByRole('button', { name: 'Overview' }));
    expect(back).toHaveBeenCalledTimes(1);
  });
});
