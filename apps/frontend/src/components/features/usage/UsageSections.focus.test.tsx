// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getOwnerContainers,
  type OwnerContainer,
  type OwnerContainerList,
} from '@/lib/api/ownerUsage';
import { UsageSections } from './UsageSections';
import { expectWaiting, held, press } from '@/test/heldRequest';

// A browser takes focus from a disabled button, and from one removed.

vi.mock('@/lib/api/ownerUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/ownerUsage')>()),
  getOwnerContainers: vi.fn(),
}));
vi.mock('./UsageHistory', () => ({ UsageHistory: () => null }));
vi.mock('./ContextInsights', () => ({ ContextInsights: () => null }));

function box(id: string): OwnerContainer {
  return {
    id,
    state: 'stopped',
    repo: `example-org/${id}`,
    chats: [],
    chat_count: 0,
    cpu_limit_cores: 2,
    memory_limit_bytes: 4 * 1024 ** 3,
    reading: null,
    created_at: '2026-10-15T08:00:00Z',
    last_activity_at: '2026-10-15T11:50:00Z',
    idle_deadline: null,
  };
}

const NO_CONTAINERS: OwnerContainerList['counts'] = {
  starting: 0,
  running: 0,
  stopping: 0,
  stopped: 0,
  stored: 0,
  deleting: 0,
  unavailable: 0,
};

function list(ids: string[], nextCursor: string | null): OwnerContainerList {
  return {
    observed_at: '2026-10-15T12:00:00Z',
    counts: { ...NO_CONTAINERS, stopped: 5 },
    total_count: 5,
    current: { cpu_cores: 0, memory_bytes: 0, measured: 0, unmeasured: 0 },
    containers: ids.map(box),
    next_cursor: nextCursor,
  };
}

function heldPage() {
  const answer = held<OwnerContainerList>();
  vi.mocked(getOwnerContainers).mockReturnValueOnce(answer.promise);
  return (value: OwnerContainerList) => act(async () => answer.resolve(value));
}

function pressShowMore(name: string) {
  const button = screen.getByRole('button', { name });
  press(button);
  return button;
}

const rowOf = (id: string) => screen.getByText(`example-org/${id}`).closest('li');

beforeEach(() => {
  vi.mocked(getOwnerContainers).mockResolvedValueOnce(list(['one', 'two'], 'cursor-1'));
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it('keeps focus on Show more while a page is read, and while there are more', async () => {
  render(
    <LocaleProvider>
      <UsageSections />
    </LocaleProvider>,
  );
  await screen.findByText('example-org/one');
  const answer = heldPage();
  const button = pressShowMore('Show 3 more');
  expect(button).toHaveTextContent('Loading…');
  expectWaiting(button, getOwnerContainers, 2);

  await answer(list(['three'], 'cursor-2'));
  await screen.findByText('example-org/three');
  expect(button).toHaveTextContent('Show 2 more');
  expect(button).toHaveAttribute('aria-disabled', 'false');
  expect(button).toHaveFocus();
});

it('moves focus to the first row of the last page once Show more is gone', async () => {
  render(
    <LocaleProvider>
      <UsageSections />
    </LocaleProvider>,
  );
  await screen.findByText('example-org/one');
  const answer = heldPage();
  pressShowMore('Show 3 more');
  await answer(list(['three', 'four', 'five'], null));
  await waitFor(() => expect(screen.queryByRole('button', { name: /^Show/ })).toBeNull());
  expect(rowOf('three')).toHaveFocus();
});
