// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';

import { DISCLOSURE_SUMMARY, DisclosureChevron } from './DisclosureChevron';

afterEach(cleanup);

describe('DisclosureChevron', () => {
  it('turns with its details on the snappy spring, hidden from the accessibility tree', () => {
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
    expect(chevron).toHaveClass('duration-snappy', 'ease-spring-snappy');
    expect(chevron.getAttribute('class')!.match(/(^|\s)(duration|ease)-\S+/g)).toHaveLength(2);
    expect(container.querySelector('summary')).toHaveClass(
      'list-none',
      '[&::-webkit-details-marker]:hidden',
    );
  });

  it('turns with `open` outside a summary', () => {
    const { container, rerender } = render(<DisclosureChevron open={false} />);
    const chevron = container.querySelector('[data-disclosure-chevron]')!;
    expect(chevron).not.toHaveClass('rotate-90');
    rerender(<DisclosureChevron open />);
    expect(chevron).toHaveClass('rotate-90');
    // At the end of a list it points at what it opens, and back up at what it closes.
    rerender(<DisclosureChevron atEnd />);
    expect(chevron).toHaveClass('rotate-90');
    rerender(<DisclosureChevron atEnd open />);
    expect(chevron).toHaveClass('-rotate-90');
  });
});
