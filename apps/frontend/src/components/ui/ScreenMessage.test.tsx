// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { ScreenMessage } from './ScreenMessage';

afterEach(cleanup);

describe('a screen message', () => {
  it('names the page, says why, and offers a way on, with no provider around it', () => {
    render(
      <ScreenMessage
        lang="en"
        title="Page not found"
        actions={<button type="button">Retry</button>}
      >
        There is no page at this address.
      </ScreenMessage>,
    );
    const heading = screen.getByRole('heading', { level: 1, name: 'Page not found' });
    expect(heading.parentElement).toHaveAttribute('lang', 'en');
    expect(heading.nextElementSibling).toHaveTextContent('There is no page at this address.');
    expect(screen.getByRole('button', { name: 'Retry' })).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.queryByRole('main')).not.toBeInTheDocument();
  });

  it('announces an error, and is the main landmark where it is the whole page', () => {
    render(
      <ScreenMessage as="main" title="Sign-in is not set up" alert>
        Finish the setup first.
      </ScreenMessage>,
    );
    expect(screen.getByRole('alert')).toHaveTextContent(/^Finish the setup first\.$/);
    expect(screen.getByRole('main')).toContainElement(screen.getByRole('alert'));
  });
});
