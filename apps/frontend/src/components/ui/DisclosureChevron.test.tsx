// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { DISCLOSURE_SUMMARY, DisclosureChevron } from './DisclosureChevron';

afterEach(cleanup);

describe('DisclosureChevron', () => {
  it('turns with its details in the short motion time, hidden from the accessibility tree', () => {
    const { container } = render(
      <details>
        <summary className={DISCLOSURE_SUMMARY}>
          <DisclosureChevron />
          Configuration
        </summary>
        Body
      </details>,
    );
    const chevron = container.querySelector('[data-disclosure-chevron]')!;
    expect(chevron).toHaveAttribute('aria-hidden', 'true');
    expect(chevron).toHaveClass('transition-transform', '[details[open]>summary_&]:rotate-90');
    // No duration or easing of its own: a transition's default is the short
    // motion time on the shared easing.
    expect(chevron.getAttribute('class')).not.toMatch(/(^|\s)(duration|ease)-/);
    // The browser's own triangle is hidden, so only the chevron shows.
    expect(container.querySelector('summary')).toHaveClass(
      'list-none',
      '[&::-webkit-details-marker]:hidden',
    );
  });

  it('points by `open` outside a summary', () => {
    const { container, rerender } = render(<DisclosureChevron open={false} />);
    const chevron = () => container.querySelector('[data-disclosure-chevron]')!;
    expect(chevron()).not.toHaveClass('rotate-90');
    rerender(<DisclosureChevron open />);
    expect(chevron()).toHaveClass('rotate-90');
  });
});
