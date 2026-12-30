// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import { getRecentSaves } from '@/lib/api/adminConfiguration';
import { appQueryClient } from '@/lib/query/appQueryClient';
import { ADA } from '@/test/settings';

import { LastSaved } from './LastSaved';

vi.mock('@/components/providers/AuthProvider', () => ({ useSignedInAccount: () => 'acc-me' }));
vi.mock('@/lib/api/adminConfiguration', () => ({ getRecentSaves: vi.fn() }));

const saves = vi.mocked(getRecentSaves);
type Saves = Awaited<ReturnType<typeof getRecentSaves>>;
const savedAt = (at: string) =>
  ({ changes: [{ id: 1, at, by: ADA, note: null }], next_before: null }) as unknown as Saves;

const shown = () => document.querySelector('time')?.dateTime;

afterEach(() => {
  cleanup();
  appQueryClient.clear();
  saves.mockReset();
});

it('is read again once something was saved', async () => {
  const [first, second] = ['2026-12-29T10:00:00Z', '2026-12-30T11:30:00Z'];
  saves.mockResolvedValueOnce(savedAt(first)).mockResolvedValueOnce(savedAt(second));
  const { rerender } = render(<LastSaved document="sandbox-archive" revision={1} />);
  await waitFor(() => expect(shown()).toBe(first));

  rerender(<LastSaved document="sandbox-archive" revision={2} />);
  await waitFor(() => expect(shown()).toBe(second));
  expect(saves).toHaveBeenCalledTimes(2);
});

it('says why it cannot tell', async () => {
  saves.mockRejectedValue(new Error('Connection lost'));
  render(<LastSaved document="sandbox-archive" revision={1} />);
  expect(
    await screen.findByText('Could not read when it was saved last: Connection lost'),
  ).toBeVisible();
});
