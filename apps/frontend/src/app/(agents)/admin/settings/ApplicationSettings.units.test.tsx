// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { openReview } from '@/components/features/admin/values/editingTestHelpers';

import { openAbout } from '../aboutTestFixtures';
import ApplicationSettings from './ApplicationSettings';

vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: async () => ({
    revision: 1,
    definitions: [
      {
        key: 'accounts.session_ttl_days',
        label: 'Sign in again after',
        unit: 'days',
        description: '',
        category: 'Accounts',
        kind: 'integer',
        default: 30,
        secret: false,
      },
    ],
    values: { 'accounts.session_ttl_days': 1 },
    secret_configured: {},
  }),
  setAgentAdminSettings: vi.fn(),
}));

afterEach(cleanup);

it('writes an amount with its unit, one of it included, in the row and in the review', async () => {
  render(<ApplicationSettings />);
  const field = await screen.findByLabelText('Sign in again after');
  expect(field).toHaveValue('1');
  expect(openAbout('Sign in again after')).toHaveTextContent('30 days');

  fireEvent.change(field, { target: { value: '2' } });
  const review = await openReview();
  expect(review).toHaveTextContent(/1 day(?!s).*2 days/);
});
