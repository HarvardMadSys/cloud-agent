// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { openReview, saveIn } from '@/components/features/admin/values/editingTestHelpers';
import { ToastProvider } from '@/components/providers/ToastProvider';
import * as api from '@/lib/api/adminConfiguration';
import { settingsServer } from '@/test/settings';

import { SettingsPages } from './SettingsPages';

vi.mock('next/navigation', async () => (await import('@/test/windowNavigation')).windowNavigation);
vi.mock('@/components/providers/AuthProvider', async (original) => ({
  ...(await original<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => 'admin-a',
}));
vi.mock('@/lib/api/adminConfiguration', async (original) => ({
  ...(await original<typeof import('@/lib/api/adminConfiguration')>()),
  getConfiguration: vi.fn(),
  saveConfiguration: vi.fn(),
}));
vi.mock('@/lib/api/adminSettings', () => ({
  getAgentAdminSettings: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));
vi.mock('@/lib/api/compute', async (original) => ({
  ...(await original<typeof import('@/lib/api/compute')>()),
  getComputeServers: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeConnections: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeSetups: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
  getComputeProviders: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));
vi.mock('@/lib/api/admin', async (original) => ({
  ...(await original<typeof import('@/lib/api/admin')>()),
  getAgentRunnerHosts: vi.fn(async () => Promise.reject(new Error('not part of this test'))),
}));

afterEach(cleanup);

it('keeps the change and says why while the code of a save cannot be loaded', async () => {
  const server = settingsServer();
  vi.mocked(api.getConfiguration).mockImplementation(async () => server.read());
  vi.mocked(api.saveConfiguration).mockImplementation(async (change) => server.save(change));
  window.history.replaceState(null, '', '/admin/settings/general');
  render(
    <>
      <SettingsPages />
      <ToastProvider />
    </>,
  );
  vi.doMock('./configurationSave', () => Promise.reject(new TypeError('Loading chunk failed')));
  await act(async () => {});
  fireEvent.change(document.getElementById('setting-site.app_name')!, {
    target: { value: 'Course Agent' },
  });
  const review = await openReview();
  await saveIn(review);
  expect(await within(review).findByText(/^Nothing was saved, because a part of/)).toBeVisible();
  expect(api.saveConfiguration).not.toHaveBeenCalled();

  vi.doUnmock('./configurationSave');
  await saveIn(review);
  expect(await screen.findByRole('button', { name: 'Undo' })).toBeVisible();
  expect(api.saveConfiguration).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('dialog')).toBeNull();
});
