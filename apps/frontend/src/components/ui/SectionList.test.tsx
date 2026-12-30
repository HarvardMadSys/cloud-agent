// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { useState } from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';

import { SectionList } from './SectionList';

afterEach(cleanup);

const ITEMS = [
  { value: 'General', label: 'General' },
  { value: 'Content', label: 'Content', unsaved: 2 },
];

function Sections() {
  const [current, setCurrent] = useState('General');
  return (
    <nav aria-label="Sections">
      <SectionList items={ITEMS} current={current} onChange={setCurrent} />
    </nav>
  );
}

it('is a list of pressed buttons, named without their counts', () => {
  render(<Sections />);
  const content = screen.getByRole('button', { name: 'Content' });
  expect(content).toHaveTextContent('2');
  fireEvent.click(content);
  expect(content).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: 'General' })).toHaveAttribute('aria-pressed', 'false');
});
