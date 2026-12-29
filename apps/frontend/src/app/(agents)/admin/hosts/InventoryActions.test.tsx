// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { createRef } from 'react';
import { afterEach, expect, it, vi } from 'vitest';

import { InventoryActions } from './InventoryActions';

afterEach(cleanup);

it('opens Operations with their number, and leads to the settings and to Add server', () => {
  const onActivity = vi.fn();
  render(<InventoryActions active={2} operationsButton={createRef()} onActivity={onActivity} />);
  const group = within(screen.getByRole('group', { name: 'Server inventory actions' }));
  const operations = group.getByRole('button', { name: /^Operations/ });
  expect(operations).toHaveTextContent('2 open');
  fireEvent.click(operations);
  expect(onActivity).toHaveBeenCalledOnce();
  expect(group.getByRole('link', { name: 'Settings' })).toHaveAttribute(
    'href',
    '/admin/settings?tab=compute',
  );
  expect(group.getByRole('link', { name: 'Add server' })).toHaveAttribute(
    'href',
    '/admin/servers/add',
  );
});
