// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  getOwnerContainers,
  type OwnerContainer,
  type OwnerContainerList,
} from '@/lib/api/ownerUsage';
import { UsageSettings } from './UsageSettings';

// The containers' Show more keeps focus while a page is read, and while there
// are more; once the last page is read it goes, and focus moves to the first
// row it added: a browser takes focus from a disabled button, and from one
// removed.

vi.mock('@/lib/api/ownerUsage', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/ownerUsage')>()),
  getOwnerContainers: vi.fn(),
}));
// The sections below the containers read their own data; they are not tested here.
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
    disk_limit_bytes: null,
    reading: null,
    created_at: '2026-10-15T09:00:00Z',
    last_activity_at: '2026-10-15T11:50:00Z',
    idle_deadline: null,
  };
}

function list(ids: string[], nextCursor: string | null): OwnerContainerList {
  return {
    observed_at: '2026-10-15T12:00:00Z',
    counts: { stopped: 5 },
    total_count: 5,
    current: { cpu_cores: 0, memory_bytes: 0, measured: 0, unmeasured: 0 },
    containers: ids.map(box),
    next_cursor: nextCursor,
  };
}

/** The next page, held until the test answers it. */
function heldPage() {
  let answer!: (value: OwnerContainerList) => void;
  vi.mocked(getOwnerContainers).mockReturnValueOnce(
    new Promise((resolve) => {
      answer = resolve;
    }),
  );
  return (value: OwnerContainerList) => act(async () => answer(value));
}

/** Press Show more as a keyboard user would: it has focus, and it is clicked. */
function pressShowMore(name: string) {
  const button = screen.getByRole('button', { name });
  button.focus();
  fireEvent.click(button);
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
      <UsageSettings />
    </LocaleProvider>,
  );
  await screen.findByText('example-org/one');
  const answer = heldPage();
  const button = pressShowMore('Show 3 more');
  expect(button).toHaveTextContent('Loading…');
  expect(button).toHaveAttribute('aria-disabled', 'true');
  expect(button).toBeEnabled();
  expect(button).toHaveFocus();
  // The first read, then this page: a second press reads nothing more.
  fireEvent.click(button);
  expect(getOwnerContainers).toHaveBeenCalledTimes(2);

  await answer(list(['three'], 'cursor-2'));
  await screen.findByText('example-org/three');
  expect(button).toHaveTextContent('Show 2 more');
  expect(button).toHaveAttribute('aria-disabled', 'false');
  expect(button).toHaveFocus();
});

it('moves focus to the first row of the last page once Show more is gone', async () => {
  render(
    <LocaleProvider>
      <UsageSettings />
    </LocaleProvider>,
  );
  await screen.findByText('example-org/one');
  const answer = heldPage();
  pressShowMore('Show 3 more');
  await answer(list(['three', 'four', 'five'], null));
  await waitFor(() => expect(screen.queryByRole('button', { name: /^Show/ })).toBeNull());
  expect(rowOf('three')).toHaveFocus();
});
