// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import type { AdminUsageAggregate } from '@/lib/api/adminUsage';
import {
  getOwnerResources,
  getOwnerTokens,
  type OwnerResourceHistory,
  type OwnerTokenUsage,
  type UsageRangePreset,
} from '@/lib/api/ownerUsage';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { UsageHistory } from './UsageHistory';
import '@/lib/i18n/dictionaries/usage';

const session = vi.hoisted(() => ({ account: 'alice' }));
vi.mock('@/lib/api/ownerUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/ownerUsage')>()),
  getOwnerTokens: vi.fn(),
  getOwnerResources: vi.fn(),
}));
vi.mock('@/components/providers/AuthProvider', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/providers/AuthProvider')>()),
  useSignedInAccount: () => session.account,
}));

const PERIOD = {
  since: '2026-10-09T00:00:00Z',
  until: '2026-10-15T12:00:00Z',
} as const;

function range(preset: UsageRangePreset) {
  return {
    ...PERIOD,
    period: { ...PERIOD, preset, bucket: 'day' as const, first_record_at: null },
  };
}

function tokens(preset: UsageRangePreset, tokensIn: number): OwnerTokenUsage {
  const usage: AdminUsageAggregate = {
    run_count: 3,
    totals: { tokens_in: tokensIn, tokens_out: 0, cache_read: 0, cache_write: 0, reasoning: null },
    unknown_rows: null,
    status_counts: { available: 3, partial: 0, pending: 0, unavailable: 0 },
    active_runs: 0,
  };
  return {
    ...range(preset),
    generated_at: PERIOD.until,
    summary: usage,
    days: [],
    by_model: { group_count: 1, groups: [{ key: 'glm-5.1', usage }], other: null },
  };
}

function resources(preset: UsageRangePreset, hours: number): OwnerResourceHistory {
  return {
    ...range(preset),
    generated_at: PERIOD.until,
    totals: {
      running_seconds: hours * 3600,
      measured_seconds: hours * 3600,
      cpu_core_seconds: 0,
      memory_byte_seconds: 0,
    },
    days: [],
  };
}

const figure = (label: string) =>
  screen.getByText(label, { selector: 'dt' }).parentElement!.querySelector('dd')!.textContent;
const figures = () => [figure('Tokens'), figure('Container running time')];

const page = (preset: UsageRangePreset) => (
  <LocaleProvider>
    <UsageHistory range={preset} />
  </LocaleProvider>
);

/** The next read of both halves, to be answered when the test chooses. */
function nextReads() {
  const [tokenRead, resourceRead] = [held<OwnerTokenUsage>(), held<OwnerResourceHistory>()];
  vi.mocked(getOwnerTokens).mockReturnValueOnce(tokenRead.promise);
  vi.mocked(getOwnerResources).mockReturnValueOnce(resourceRead.promise);
  return { tokenRead, resourceRead };
}

/** The page as it stands once the last seven days have been read. */
async function lastWeek() {
  const { tokenRead, resourceRead } = nextReads();
  const view = render(page('7d'));
  await tokenRead.answer(tokens('7d', 120_000));
  await resourceRead.answer(resources('7d', 10));
  expect(figures()).toEqual(['120K', '10 h']);
  return view;
}

beforeEach(() => {
  session.account = 'alice';
  clearAccountResources();
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('keeps the figures of the range before on screen until those of the next are read', async () => {
  const view = await lastWeek();
  const { tokenRead, resourceRead } = nextReads();
  view.rerender(page('30d'));
  expect(figures()).toEqual(['120K', '10 h']);
  expect(screen.getByText('glm-5.1')).toBeInTheDocument();

  await tokenRead.answer(tokens('30d', 900_000));
  await resourceRead.answer(resources('30d', 40));
  expect(figures()).toEqual(['900K', '40 h']);
});

it('takes the figures of the range before away when the next cannot be read', async () => {
  const view = await lastWeek();
  const { tokenRead, resourceRead } = nextReads();
  view.rerender(page('30d'));
  await tokenRead.refuse(new Error('offline'));
  await resourceRead.answer(resources('30d', 40));
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(figures()).toEqual(['—', '40 h']);
});

it('keeps the figures it has when reading them again fails', async () => {
  (await lastWeek()).unmount();
  const { tokenRead, resourceRead } = nextReads();
  render(page('7d'));
  await tokenRead.refuse(new Error('offline'));
  await resourceRead.answer(resources('7d', 11));
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(figures()).toEqual(['120K', '11 h']);
});

it('keeps the notice and the focus on Retry while it reads again, until it has the figures', async () => {
  const first = nextReads();
  render(page('7d'));
  await first.tokenRead.refuse(new Error('offline'));
  await first.resourceRead.answer(resources('7d', 10));

  // The half that was read is not asked for again.
  const again = nextReads();
  const retry = screen.getByRole('button', { name: 'Retry' });
  press(retry);
  expectWaiting(retry, getOwnerTokens, 2);
  expect(getOwnerResources).toHaveBeenCalledTimes(1);
  await again.tokenRead.answer(tokens('7d', 120_000));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(figures()).toEqual(['120K', '10 h']);
});

it('shows the figures at once on the next visit after a Retry that failed too', async () => {
  (await lastWeek()).unmount();
  for (const read of [getOwnerTokens, getOwnerResources]) {
    vi.mocked(read).mockRejectedValue(new Error('offline'));
  }
  const view = render(page('7d'));
  const retry = (await screen.findAllByRole('button', { name: 'Retry' }))[0];
  press(retry);
  await waitFor(() => expect(getOwnerTokens).toHaveBeenCalledTimes(3));
  await screen.findAllByRole('alert');
  view.unmount();

  nextReads();
  render(page('7d'));
  expect(figures()).toEqual(['120K', '10 h']);
});

/** On the last seven days, with only the tokens kept of the last thirty. */
async function halfOfTheMonth() {
  const view = await lastWeek();
  const month = nextReads();
  view.rerender(page('30d'));
  await month.tokenRead.answer(tokens('30d', 900_000));
  await month.resourceRead.refuse(new Error('offline'));
  const week = nextReads();
  view.rerender(page('7d'));
  await week.tokenRead.answer(tokens('7d', 120_000));
  await week.resourceRead.answer(resources('7d', 10));
  return view;
}

it('keeps both figures of the range before when only one of the next is kept', async () => {
  const view = await halfOfTheMonth();
  const { tokenRead, resourceRead } = nextReads();
  view.rerender(page('30d'));
  expect(figures()).toEqual(['120K', '10 h']);
  await tokenRead.answer(tokens('30d', 900_000));
  await resourceRead.answer(resources('30d', 40));
  expect(figures()).toEqual(['900K', '40 h']);
});

it('changes both figures to the next range together', async () => {
  const view = await lastWeek();
  const { tokenRead, resourceRead } = nextReads();
  view.rerender(page('30d'));
  await tokenRead.answer(tokens('30d', 900_000));
  expect(figures()).toEqual(['120K', '10 h']);
  await resourceRead.answer(resources('30d', 40));
  expect(figures()).toEqual(['900K', '40 h']);
});

it('says at once that one half of the next range failed, and reads it again on Retry', async () => {
  const view = await lastWeek();
  const { tokenRead, resourceRead } = nextReads();
  view.rerender(page('30d'));
  await tokenRead.refuse(new Error('offline'));
  expect(screen.getByRole('alert')).toBeInTheDocument();
  const again = nextReads();
  press(screen.getByRole('button', { name: 'Retry' }));
  expect(getOwnerTokens).toHaveBeenCalledTimes(3);
  await again.tokenRead.answer(tokens('30d', 900_000));
  await resourceRead.answer(resources('30d', 40));
  expect(screen.queryByRole('alert')).toBeNull();
  expect(figures()).toEqual(['900K', '40 h']);
});

it('shows no figures of an account once another has signed in', async () => {
  const view = await lastWeek();
  session.account = 'bob';
  nextReads();
  view.rerender(page('7d'));
  expect(figures()).toEqual(['—', '—']);
});
