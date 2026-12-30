// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ComingName } from './ComingName';

const WORDS = "Declined jules@example.test (…ZY92YR)'s application";

describe('ComingName', () => {
  it.each([false, true])('keeps a short ID in one piece, while its name comes: %s', (coming) => {
    const { container } = render(
      <ComingName coming={coming} className="w-44" keepsLines>
        {WORDS}
      </ComingName>,
    );
    expect(container).toHaveTextContent(WORDS);
    expect(screen.getByText('(…ZY92YR)')).toHaveClass('whitespace-nowrap');
  });

  it('keeps it in one piece in words that have one line', () => {
    render(
      <ComingName coming={false} className="w-32">
        {WORDS}
      </ComingName>,
    );
    expect(screen.getByText('(…ZY92YR)')).toHaveClass('whitespace-nowrap');
  });

  it('leaves words without an ID as they are', () => {
    const { container } = render(
      <ComingName coming={false} className="w-44" keepsLines>
        Changed 4 settings
      </ComingName>,
    );
    expect(container.innerHTML).toBe('Changed 4 settings');
  });
});
