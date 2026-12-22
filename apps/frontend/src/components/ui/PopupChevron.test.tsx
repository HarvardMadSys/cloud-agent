// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { PopupChevron } from './PopupChevron';

afterEach(cleanup);

it('points down, and up while its popup is open', () => {
  const { container, rerender } = render(<PopupChevron open={false} />);
  const chevron = container.querySelector('[data-popup-chevron]')!;
  expect(chevron).toHaveAttribute('aria-hidden', 'true');
  expect(chevron).not.toHaveClass('rotate-180');
  rerender(<PopupChevron open />);
  expect(chevron).toHaveClass('rotate-180', 'duration-snappy', 'ease-spring-snappy');
});
