// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { updateOperatorModelConnection } from '@/lib/api/adminOperatorModels';

import { ConnectionDialog } from './ConnectionDialog';
import { PROVIDED_ID, providedConnection } from './modelsTestFixtures';

vi.mock('@/lib/api/adminOperatorModels', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/adminOperatorModels')>()),
  updateOperatorModelConnection: vi.fn(),
}));

afterEach(cleanup);

it('compares with the connection it opened with, also when it is given a newer one', async () => {
  vi.mocked(updateOperatorModelConnection).mockResolvedValue(providedConnection());
  const form = (connection = providedConnection()) => (
    <ConnectionDialog
      connection={connection}
      onSaved={vi.fn()}
      onCancel={vi.fn()}
      onAccessDenied={vi.fn()}
    />
  );
  const { rerender } = render(form());
  rerender(form(providedConnection({ base_url: 'https://moved.example.com/v1' })));
  fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Mine' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  // The Base URL that another administrator saved is not put back.
  await waitFor(() =>
    expect(updateOperatorModelConnection).toHaveBeenCalledExactlyOnceWith(PROVIDED_ID, {
      name: 'Mine',
    }),
  );
});
