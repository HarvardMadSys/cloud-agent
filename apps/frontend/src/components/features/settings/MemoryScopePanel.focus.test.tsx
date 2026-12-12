// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  clearMemories,
  deleteMemory,
  getMemories,
  restoreMemory,
  setMemoryEnabled,
  updateMemory,
  type AgentMemory,
  type AgentMemoryScope,
} from '@/lib/api/agentMemory';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { MemoryScopePanel } from './MemoryScopePanel';

vi.mock('@/lib/api/agentMemory', () => ({
  getMemories: vi.fn(),
  addMemory: vi.fn(),
  updateMemory: vi.fn(),
  deleteMemory: vi.fn(),
  restoreMemory: vi.fn(),
  clearMemories: vi.fn(),
  setMemoryEnabled: vi.fn(),
  setNativeImport: vi.fn(),
}));

function memory(id: string, content: string, archived = false): AgentMemory {
  return {
    id,
    repo: null,
    content,
    description: content,
    status: archived ? 'archived' : 'active',
    origin: 'manual',
    source_job_ids: [],
    version: 1,
    created_at: '2026-10-14T00:00:00Z',
    updated_at: '2026-10-14T00:00:00Z',
    last_used_at: null,
    archived_at: archived ? '2026-10-13T00:00:00Z' : null,
  };
}

const first = memory('m1', 'Use pnpm.');
const second = memory('m2', 'Reply in Chinese.');
const oldest = memory('a1', 'Use npm.', true);
const older = memory('a2', 'Use yarn.', true);
const scope: AgentMemoryScope = {
  repo: null,
  enabled: true,
  memories: [first, second],
  archived: [oldest, older],
};

/** A request that answers only when the test says so. */
function held<T>() {
  let answer!: (value: T) => void;
  const promise = new Promise<T>((resolve) => {
    answer = resolve;
  });
  return { promise, answer: (value: T) => act(async () => answer(value)) };
}

async function shown() {
  render(
    <LocaleProvider>
      <MemoryScopePanel repo={null} />
    </LocaleProvider>,
  );
  await screen.findByText(first.content);
}

const row = (content: string) => screen.getByText(content).closest('li')!;

/** Press `control` as a keyboard user would: it has focus, and it is clicked. */
function press(control: HTMLElement) {
  control.focus();
  fireEvent.click(control);
}

/** While its change is sent, the control pressed keeps focus and a second press does nothing. */
function staysFocusedWhileSent(control: HTMLElement, request: unknown, calls = 1) {
  expect(control).toHaveAttribute('aria-disabled', 'true');
  expect(control).toBeEnabled();
  expect(control).toHaveFocus();
  fireEvent.click(control);
  expect(request).toHaveBeenCalledTimes(calls);
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(getMemories).mockResolvedValue(scope);
});
afterEach(cleanup);

describe('memory controls keep focus where the owner was', () => {
  it('on the Use memory switch, through the change and after it', async () => {
    const saving = held<AgentMemoryScope>();
    vi.mocked(setMemoryEnabled).mockReturnValueOnce(saving.promise);
    await shown();
    const toggle = screen.getByRole('switch', { name: 'Use memory' });
    press(toggle);
    staysFocusedWhileSent(toggle, setMemoryEnabled);
    await saving.answer({ ...scope, enabled: false });
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(toggle).toHaveAttribute('aria-disabled', 'false');
    expect(toggle).toHaveFocus();
  });

  it('on Edit, once Save or Cancel closes the editor', async () => {
    const saving = held<AgentMemory>();
    vi.mocked(updateMemory).mockReturnValueOnce(saving.promise);
    await shown();
    fireEvent.click(within(row(first.content)).getByRole('button', { name: 'Edit' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'Memory text' }), {
      target: { value: 'Use pnpm 9.' },
    });
    const save = screen.getByRole('button', { name: 'Save' });
    press(save);
    staysFocusedWhileSent(save, updateMemory);
    vi.mocked(getMemories).mockResolvedValue({
      ...scope,
      memories: [{ ...first, content: 'Use pnpm 9.' }, second],
    });
    await saving.answer({ ...first, content: 'Use pnpm 9.' });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Save' })).toBeNull());
    expect(within(row('Use pnpm 9.')).getByRole('button', { name: 'Edit' })).toHaveFocus();

    fireEvent.click(within(row(second.content)).getByRole('button', { name: 'Edit' }));
    press(screen.getByRole('button', { name: 'Cancel' }));
    expect(within(row(second.content)).getByRole('button', { name: 'Edit' })).toHaveFocus();
  });

  it('on the memory that takes a deleted one’s place, and on Delete when kept', async () => {
    const deleting = held<void>();
    vi.mocked(deleteMemory).mockReturnValueOnce(deleting.promise);
    await shown();
    const remove = within(row(first.content)).getByRole('button', { name: 'Delete' });
    fireEvent.click(remove);
    press(within(row(first.content)).getByRole('button', { name: 'Cancel' }));
    expect(remove).toHaveFocus();

    fireEvent.click(remove);
    const confirm = within(row(first.content)).getByRole('button', { name: 'Yes, delete' });
    press(confirm);
    staysFocusedWhileSent(confirm, deleteMemory);
    vi.mocked(getMemories).mockResolvedValue({ ...scope, memories: [second] });
    await deleting.answer();
    await waitFor(() => expect(screen.queryByText(first.content)).toBeNull());
    expect(within(row(second.content)).getByRole('button', { name: 'Edit' })).toHaveFocus();

    // The last one gone, the field for a new memory is next.
    vi.mocked(deleteMemory).mockResolvedValueOnce(undefined);
    vi.mocked(getMemories).mockResolvedValue({ ...scope, memories: [] });
    fireEvent.click(within(row(second.content)).getByRole('button', { name: 'Delete' }));
    press(within(row(second.content)).getByRole('button', { name: 'Yes, delete' }));
    await waitFor(() => expect(screen.queryByText(second.content)).toBeNull());
    expect(screen.getByRole('textbox', { name: 'New memory' })).toHaveFocus();
  });

  it('on Clear, once its confirmation closes', async () => {
    const clearing = held<void>();
    vi.mocked(clearMemories).mockReturnValueOnce(clearing.promise);
    await shown();
    const clear = screen.getByRole('button', { name: 'Clear' });
    fireEvent.click(clear);
    press(screen.getByRole('button', { name: 'Cancel' }));
    expect(clear).toHaveFocus();

    fireEvent.click(clear);
    const confirm = screen.getByRole('button', { name: 'Yes, clear' });
    press(confirm);
    staysFocusedWhileSent(confirm, clearMemories);
    vi.mocked(getMemories).mockResolvedValue({ ...scope, memories: [], archived: [] });
    await clearing.answer();
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Yes, clear' })).toBeNull());
    expect(clear).toHaveFocus();
  });

  it('on the next archived memory once one is restored, then on the one restored', async () => {
    const restoring = held<AgentMemory>();
    vi.mocked(restoreMemory).mockReturnValueOnce(restoring.promise);
    await shown();
    fireEvent.click(screen.getByText('Archived (2)'));
    const restore = within(row(oldest.content)).getByRole('button', { name: 'Restore' });
    press(restore);
    staysFocusedWhileSent(restore, restoreMemory);
    const restored = { ...oldest, status: 'active' as const, archived_at: null };
    vi.mocked(getMemories).mockResolvedValue({
      ...scope,
      memories: [first, second, restored],
      archived: [older],
    });
    await restoring.answer(restored);
    await waitFor(() => expect(screen.getByText('Archived (1)')).toBeInTheDocument());
    expect(within(row(older.content)).getByRole('button', { name: 'Restore' })).toHaveFocus();

    vi.mocked(restoreMemory).mockResolvedValueOnce({ ...older, status: 'active' });
    vi.mocked(getMemories).mockResolvedValue({
      ...scope,
      memories: [first, second, restored, { ...older, status: 'active', archived_at: null }],
      archived: [],
    });
    press(within(row(older.content)).getByRole('button', { name: 'Restore' }));
    await waitFor(() => expect(screen.queryByText(/Archived/)).toBeNull());
    expect(within(row(older.content)).getByRole('button', { name: 'Edit' })).toHaveFocus();
  });

  it('on the first memory of the last archive page, once Show more is gone', async () => {
    vi.mocked(getMemories).mockResolvedValueOnce({
      ...scope,
      archived: [oldest],
      archived_next_cursor: 'cursor',
    });
    const loading = held<AgentMemoryScope>();
    vi.mocked(getMemories).mockReturnValueOnce(loading.promise);
    await shown();
    fireEvent.click(screen.getByText('Archived (1+)'));
    const more = screen.getByRole('button', { name: 'Show more' });
    press(more);
    // The scope's first read, then this page: one press, one read.
    staysFocusedWhileSent(more, getMemories, 2);
    await loading.answer({ ...scope, archived: [older], archived_next_cursor: null });
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Show more' })).toBeNull());
    expect(within(row(older.content)).getByRole('button', { name: 'Restore' })).toHaveFocus();
  });
});
