// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { Duration } from './Duration';

afterEach(cleanup);

it('has the seconds of an hour or more in its tip, before what else the tip says', () => {
  const { rerender } = render(<Duration ms={6_490_000} />);
  expect(screen.getByText('1h 48m')).toHaveAttribute('title', '1h 48m 10s');

  rerender(<Duration ms={6_490_000} tip="Tool time" />);
  expect(screen.getByText('1h 48m')).toHaveAttribute('title', '1h 48m 10s\nTool time');

  rerender(<Duration ms={42_000} />);
  expect(screen.getByText('42s')).not.toHaveAttribute('title');
});

it('says the whole of it in the text, with no more of it in the tip', () => {
  const { rerender } = render(<Duration whole ms={6_490_000} />);
  expect(screen.getByText('1h 48m 10s')).not.toHaveAttribute('title');

  rerender(<Duration whole ms={6_490_000} tip="Tool time" />);
  expect(screen.getByText('1h 48m 10s')).toHaveAttribute('title', 'Tool time');
});

it('draws what stands in for a length that was not measured', () => {
  const { container, rerender } = render(<Duration ms={null} none="—" />);
  expect(container).toHaveTextContent(/^—$/);

  rerender(<Duration ms={Number.NaN} />);
  expect(container).toBeEmptyDOMElement();
});
