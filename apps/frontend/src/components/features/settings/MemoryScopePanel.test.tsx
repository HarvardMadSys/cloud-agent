// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import {
  addMemory,
  approveMemory,
  deleteMemory,
  getMemories,
  setMemoryEnabled,
  setNativeImport,
  restoreMemory,
  updateMemory,
  type AgentMemory,
  type AgentMemoryScope,
} from '@/lib/api/agentMemory';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { MemoryScopePanel } from './MemoryScopePanel';
import { memoryScope } from '@/components/features/agents/accountReads';
import { deferred } from '@/test/deferred';
import { held, press } from '@/test/heldRequest';
import { agentMemory, agentMemoryScope } from '@/test/responses';

// Chinese loads on demand, and these tests read it synchronously.
beforeAll(async () => {
  await loadDictionary('zh-CN');
});

vi.mock('@/lib/api/agentMemory', () => ({
  getMemories: vi.fn(),
  addMemory: vi.fn(),
  approveMemory: vi.fn(),
  updateMemory: vi.fn(),
  deleteMemory: vi.fn(),
  restoreMemory: vi.fn(),
  clearMemories: vi.fn(),
  setMemoryEnabled: vi.fn(),
  setNativeImport: vi.fn(),
}));

function memory(changes: Partial<AgentMemory> = {}): AgentMemory {
  return agentMemory({
    id: 'm1',
    repo: 'alice/api',
    content: 'Use pnpm, not npm.',
    origin: 'agent',
    version: 2,
    last_used_at: '2026-10-14T08:00:00Z',
    ...changes,
  });
}

const saved = memory();
const written = memory({
  id: 'm2',
  content: 'Reply in Chinese.',
  origin: 'manual',
  last_used_at: null,
});
const old = memory({
  id: 'm0',
  content: 'Use npm.',
});
const scope: AgentMemoryScope = agentMemoryScope({
  repo: 'alice/api',
  native_import: true,
  memories: [saved, written],
  archived: [old],
});

function panel() {
  return (
    <LocaleProvider>
      <MemoryScopePanel repo="alice/api" />
    </LocaleProvider>
  );
}

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(getMemories).mockResolvedValue(scope);
});
afterEach(cleanup);

describe('one scope of durable memories', () => {
  it('opens with the last memories, takes a change at once, and drops the read it overtook', async () => {
    const panel = () => (
      <LocaleProvider>
        <MemoryScopePanel account="alice" repo="alice/api" />
      </LocaleProvider>
    );
    vi.mocked(getMemories).mockResolvedValue(scope);
    const first = render(panel());
    await screen.findByText(saved.content);
    first.unmount();

    const behind = deferred<AgentMemoryScope>();
    vi.mocked(getMemories).mockReturnValueOnce(behind.promise);
    vi.mocked(setMemoryEnabled).mockResolvedValue({ ...scope, enabled: false });
    render(panel());
    expect(screen.getByText(saved.content)).toBeInTheDocument();
    const [enabled] = screen.getAllByRole('switch');
    expect(enabled).toBeChecked();
    fireEvent.click(enabled);
    await waitFor(() => expect(screen.getAllByRole('switch')[0]).not.toBeChecked());
    await act(async () => behind.resolve(scope));
    expect(screen.getAllByRole('switch')[0]).not.toBeChecked();
    // Nor on the next visit.
    expect(memoryScope.last('alice', 'alice/api')).toMatchObject({ enabled: false });
  });

  it('shows no memories from before a change that was under way as the page was left', async () => {
    memoryScope.keep('alice', scope, 'alice/api');
    vi.mocked(setMemoryEnabled).mockReturnValue(new Promise(() => undefined));
    const view = render(
      <LocaleProvider>
        <MemoryScopePanel account="alice" repo="alice/api" />
      </LocaleProvider>,
    );
    fireEvent.click(screen.getAllByRole('switch')[0]);
    view.unmount();
    expect(memoryScope.last('alice', 'alice/api')).toBeNull();
  });

  it('lists memories with who saved them and when they were last used', async () => {
    render(panel());
    const agentRow = (await screen.findByText(saved.content)).closest('li')!;
    expect(within(agentRow).getByText(/Saved by an agent · Last used/)).toBeInTheDocument();
    const ownRow = screen.getByText(written.content).closest('li')!;
    expect(within(ownRow).getByText('Written by you')).toBeInTheDocument();
    expect(screen.getByText('2/30')).toBeInTheDocument();
    expect(getMemories).toHaveBeenCalledWith('alice/api', expect.any(AbortSignal));
  });

  it("marks a memory imported from an agent's own notes in its sandbox", async () => {
    const imported = memory({ id: 'm4', content: 'Run make check.', origin: 'native' });
    vi.mocked(getMemories).mockResolvedValue({ ...scope, memories: [imported] });
    render(panel());
    const row = (await screen.findByText(imported.content)).closest('li')!;
    expect(
      within(row).getByText(/Imported from an agent’s own notes · Last used/),
    ).toBeInTheDocument();
  });

  it('adds a memory to this scope and clears the draft once saved', async () => {
    vi.mocked(addMemory).mockResolvedValue(memory({ id: 'm3', content: 'Run make check.' }));
    render(panel());
    await screen.findByText(saved.content);
    const input = screen.getByRole('textbox', { name: 'New memory' });
    fireEvent.change(input, { target: { value: '  Run make check.  ' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() => expect(input).toHaveValue(''));
    expect(addMemory).toHaveBeenCalledWith('alice/api', 'Run make check.', expect.any(AbortSignal));
    expect(getMemories).toHaveBeenCalledTimes(2);
  });

  it('keeps focus in the new-memory field through an add, ready for the next one', async () => {
    const save = held<AgentMemory>();
    vi.mocked(addMemory).mockReturnValueOnce(save.promise);
    render(panel());
    await screen.findByText(saved.content);
    const input = screen.getByRole('textbox', { name: 'New memory' });
    input.focus();
    fireEvent.change(input, { target: { value: 'Run make check.' } });
    // Enter in the field: a disabled field would lose focus while the memory
    // is sent, and the next memory typed with it.
    fireEvent.submit(input.closest('form')!);
    await waitFor(() => expect(addMemory).toHaveBeenCalledTimes(1));
    expect(input).toHaveAttribute('readonly');
    expect(input).toBeEnabled();
    expect(input).toHaveFocus();
    save.resolve(memory({ id: 'm3', content: 'Run make check.' }));
    await waitFor(() => expect(input).toHaveValue(''));
    expect(input).not.toHaveAttribute('readonly');
    expect(input).toHaveFocus();

    vi.mocked(addMemory).mockResolvedValueOnce(memory({ id: 'm4', content: 'Use tabs.' }));
    fireEvent.change(input, { target: { value: 'Use tabs.' } });
    const add = screen.getByRole('button', { name: 'Add' });
    press(add);
    await waitFor(() => expect(input).toHaveValue(''));
    expect(addMemory).toHaveBeenLastCalledWith('alice/api', 'Use tabs.', expect.any(AbortSignal));
    expect(input).toHaveFocus();
  });

  it('uses the toggle response without fetching the scope again', async () => {
    vi.mocked(setMemoryEnabled).mockResolvedValue({ ...scope, enabled: false });
    render(panel());
    const toggle = await screen.findByRole('switch', { name: 'Use memory' });
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(getMemories).toHaveBeenCalledTimes(1);
    expect(setMemoryEnabled).toHaveBeenCalledWith('alice/api', false, expect.any(AbortSignal));
  });

  it("imports a repository's Claude Code notes until its owner turns that off", async () => {
    vi.mocked(setNativeImport).mockResolvedValueOnce({ ...scope, native_import: false });
    render(panel());
    const toggle = await screen.findByRole('switch', { name: 'Import Claude Code notes' });
    expect(toggle).toBeChecked();
    fireEvent.click(screen.getByRole('button', { name: 'About Import Claude Code notes' }));
    expect(
      screen.getByRole('dialog', { name: 'About Import Claude Code notes' }),
    ).toHaveTextContent('no task sees a note until you approve it');
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).not.toBeChecked());
    expect(setNativeImport).toHaveBeenCalledWith('alice/api', false, expect.any(AbortSignal));
    expect(getMemories).toHaveBeenCalledTimes(1);

    vi.mocked(setNativeImport).mockResolvedValueOnce({ ...scope, native_import: true });
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toBeChecked());
    expect(setNativeImport).toHaveBeenLastCalledWith('alice/api', true, expect.any(AbortSignal));
  });

  it('lists imported notes for approval apart from the saved memories', async () => {
    const waiting = memory({
      id: 'p1',
      content: 'Use bun.',
      origin: 'native',
      version: 0,
      last_used_at: null,
    });
    const other = memory({ ...waiting, id: 'p2', content: 'Use tabs.' });
    vi.mocked(getMemories)
      .mockResolvedValueOnce({ ...scope, pending: [waiting, other] })
      .mockResolvedValueOnce({ ...scope, pending: [other] })
      .mockResolvedValueOnce({ ...scope, pending: [] });
    vi.mocked(approveMemory).mockResolvedValueOnce({ ...waiting, version: 1 });
    vi.mocked(deleteMemory).mockResolvedValueOnce(undefined);
    render(panel());
    const section = await screen.findByRole('region', { name: 'Waiting for your approval' });
    expect(within(section).getByText('Use bun.')).toBeInTheDocument();
    fireEvent.click(within(section).getAllByRole('button', { name: 'Approve' })[0]);
    await waitFor(() => expect(within(section).queryByText('Use bun.')).not.toBeInTheDocument());
    expect(approveMemory).toHaveBeenCalledWith(waiting, expect.any(AbortSignal));
    fireEvent.click(within(section).getByRole('button', { name: 'Discard' }));
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Waiting for your approval' })).toBeNull(),
    );
    expect(deleteMemory).toHaveBeenCalledWith(other, expect.any(AbortSignal));
  });

  it('offers no note import for the memories of every project', async () => {
    vi.mocked(getMemories).mockResolvedValue({ ...scope, repo: null, native_import: false });
    render(
      <LocaleProvider>
        <MemoryScopePanel repo={null} />
      </LocaleProvider>,
    );
    expect(await screen.findByRole('switch', { name: 'Use memory' })).toBeChecked();
    expect(screen.getAllByRole('switch')).toHaveLength(1);
    expect(getMemories).toHaveBeenCalledWith(null, expect.any(AbortSignal));
  });

  it('loads another archive page only when requested', async () => {
    vi.mocked(getMemories).mockResolvedValueOnce({ ...scope, archived_next_cursor: 'cursor' });
    const older = { ...old, id: 'older', content: 'An older rule' };
    vi.mocked(getMemories).mockResolvedValueOnce({
      ...scope,
      archived: [older],
      archived_next_cursor: null,
    });
    render(panel());
    fireEvent.click(await screen.findByText('Archived (1+)'));
    expect(getMemories).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));
    expect(await screen.findByText('An older rule')).toBeInTheDocument();
    expect(screen.getByText(old.content)).toBeInTheDocument();
    expect(getMemories).toHaveBeenLastCalledWith('alice/api', expect.any(AbortSignal), 'cursor');
    expect(screen.queryByRole('button', { name: 'Show more' })).not.toBeInTheDocument();
  });

  it('edits a memory at the version shown and keeps the draft when it changed meanwhile', async () => {
    vi.mocked(updateMemory).mockRejectedValueOnce(
      new APIError('memory_changed', 'Memory changed.', 409),
    );
    render(panel());
    const row = (await screen.findByText(saved.content)).closest('li')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Edit' }));
    const editor = within(row).getByRole('textbox', { name: 'Memory text' });
    fireEvent.change(editor, { target: { value: 'Use yarn.' } });
    fireEvent.click(within(row).getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('This memory changed');
    expect(within(row).getByRole('textbox', { name: 'Memory text' })).toHaveValue('Use yarn.');
    expect(updateMemory).toHaveBeenCalledWith(
      saved,
      'Use yarn.',
      'alice/api',
      expect.any(AbortSignal),
    );

    vi.mocked(updateMemory).mockResolvedValueOnce(memory({ content: 'Use yarn.' }));
    fireEvent.click(within(row).getByRole('button', { name: 'Save' }));
    await waitFor(() =>
      expect(within(row).queryByRole('textbox', { name: 'Memory text' })).not.toBeInTheDocument(),
    );
  });

  it('asks before deleting and restores archived memories', async () => {
    render(panel());
    const row = (await screen.findByText(saved.content)).closest('li')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Delete' }));
    expect(deleteMemory).not.toHaveBeenCalled();
    fireEvent.click(within(row).getByRole('button', { name: 'Yes, delete' }));
    await waitFor(() => expect(deleteMemory).toHaveBeenCalledWith(saved, expect.any(AbortSignal)));

    fireEvent.click(screen.getByText('Archived (1)'));
    fireEvent.click(screen.getByRole('button', { name: 'Restore' }));
    await waitFor(() => expect(restoreMemory).toHaveBeenCalledWith(old, expect.any(AbortSignal)));
  });

  // The service refuses more than 240 characters before it collapses whitespace and drops control
  // characters. An emoji is one character.
  const FITS: [string, string, string][] = [
    [
      'two spaces',
      `${'a'.repeat(119)}  ${'b'.repeat(120)}`,
      `${'a'.repeat(119)} ${'b'.repeat(120)}`,
    ],
    [
      'a control character',
      `${'a'.repeat(120)}\u0007${'b'.repeat(120)}`,
      'a'.repeat(120) + 'b'.repeat(120),
    ],
    [
      'a zero-width space',
      `${'a'.repeat(120)}\u200b${'b'.repeat(120)}`,
      'a'.repeat(120) + 'b'.repeat(120),
    ],
    ['emoji', '😀'.repeat(240), '😀'.repeat(240)],
  ];
  const OVER: [string, string, string][] = [
    ['one run of text', 'x'.repeat(292), '292/240'],
    ['two spaces', `${'a'.repeat(120)}  ${'b'.repeat(120)}`, '241/240'],
  ];

  async function newMemory() {
    render(panel());
    await screen.findByText(saved.content);
    return {
      field: screen.getByRole('textbox', { name: 'New memory' }),
      send: screen.getByRole('button', { name: 'Add' }),
    };
  }
  async function editedMemory() {
    render(panel());
    const row = within((await screen.findByText(saved.content)).closest('li')!);
    fireEvent.click(row.getByRole('button', { name: 'Edit' }));
    return {
      field: row.getByRole('textbox', { name: 'Memory text' }),
      send: row.getByRole('button', { name: 'Save' }),
    };
  }

  it.each(FITS)('adds a memory that fits with %s as it is stored', async (_what, typed, stored) => {
    const answer = deferred<AgentMemory>();
    vi.mocked(addMemory).mockReturnValue(answer.promise);
    const { field, send } = await newMemory();
    fireEvent.change(field, { target: { value: typed } });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    fireEvent.click(send);
    expect(addMemory).toHaveBeenCalledWith('alice/api', stored, expect.any(AbortSignal));
    expect(field).toHaveValue(typed);
    await act(async () => answer.resolve(written));
    expect(field).toHaveValue('');
  });

  it.each(FITS)('saves an edit that fits with %s as it is stored', async (_what, typed, stored) => {
    const answer = deferred<AgentMemory>();
    vi.mocked(updateMemory).mockReturnValue(answer.promise);
    const { field, send } = await editedMemory();
    fireEvent.change(field, { target: { value: typed } });
    expect(screen.getByText('240/240')).toBeInTheDocument();
    fireEvent.click(send);
    expect(updateMemory).toHaveBeenCalledWith(saved, stored, 'alice/api', expect.any(AbortSignal));
    expect(field).toHaveValue(typed);
    await act(async () => answer.resolve(saved));
    expect(field).not.toBeInTheDocument();
  });

  it.each([
    ['a new memory', newMemory],
    ['an edit', editedMemory],
  ])('keeps all of %s over the limit, and does not send it', async (_which, open) => {
    const { field, send } = await open();
    // The browser cuts a paste to `maxLength`; jsdom does not.
    expect(field).not.toHaveAttribute('maxlength');
    for (const [, typed, count] of OVER) {
      fireEvent.change(field, { target: { value: typed } });
      expect(field).toHaveValue(typed);
      expect(screen.getByRole('alert')).toHaveTextContent('at most 240 characters');
      expect(field).toHaveAccessibleDescription(new RegExp(`at most 240 characters.*${count}`));
      expect(send).toBeDisabled();
      fireEvent.submit(field.closest('form')!);
    }
    expect(addMemory).not.toHaveBeenCalled();
    expect(updateMemory).not.toHaveBeenCalled();
  });

  it('says that an edit would repeat a saved memory', async () => {
    vi.mocked(updateMemory).mockRejectedValueOnce(new APIError('memory_exists', 'No.', 409));
    render(panel());
    const row = (await screen.findByText(saved.content)).closest('li')!;
    fireEvent.click(within(row).getByRole('button', { name: 'Edit' }));
    fireEvent.click(within(row).getByRole('button', { name: 'Save' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('already saved');
  });

  it('names the reason a change was refused', async () => {
    vi.mocked(addMemory).mockRejectedValueOnce(new APIError('memory_scope_full', 'Full.', 409));
    vi.mocked(addMemory).mockRejectedValueOnce(new APIError('memory_invalid', 'Invalid.', 422));
    render(panel());
    await screen.findByText(saved.content);
    const input = screen.getByRole('textbox', { name: 'New memory' });
    fireEvent.change(input, { target: { value: 'Another rule' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('holds 30 memories you wrote');
    expect(input).toHaveValue('Another rule');
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('at most 240 characters'),
    );
  });

  it.each([
    ['length', 'at most 240 characters'],
    ['credential', 'without its value'],
    ['temporary', 'holds for every task'],
  ])('says that a memory was refused for its %s', async (reason, words) => {
    vi.mocked(addMemory).mockRejectedValueOnce(
      new APIError('memory_invalid', 'Invalid.', 422, { reason }),
    );
    render(panel());
    await screen.findByText(saved.content);
    fireEvent.change(screen.getByRole('textbox', { name: 'New memory' }), {
      target: { value: 'A rule' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(words);
  });

  it('explains a paused scope and retries a failed load', async () => {
    vi.mocked(getMemories)
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({ ...scope, enabled: false, memories: [], archived: [] });
    render(panel());
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('switch', { name: 'Use memory' })).not.toBeChecked();
    expect(screen.getByText(/tasks do not see these memories/)).toBeInTheDocument();
    expect(screen.getByText(/No memories yet/)).toBeInTheDocument();
  });

  it('offers Clear only while there is something it would delete', async () => {
    const empty = { ...scope, memories: [], pending: [], archived: [] };
    vi.mocked(getMemories).mockResolvedValueOnce(empty);
    const { unmount } = render(panel());
    const clear = await screen.findByRole('button', { name: 'Clear' });
    expect(clear).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(clear);
    expect(clear).toHaveAttribute('aria-expanded', 'false');
    unmount();
    // Clear deletes the archived memories too.
    vi.mocked(getMemories).mockResolvedValueOnce({
      ...empty,
      archived: [memory({ id: 'm9' })],
    });
    render(panel());
    expect(await screen.findByRole('button', { name: 'Clear' })).toHaveAttribute(
      'aria-disabled',
      'false',
    );
  });

  it('speaks Chinese', async () => {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    render(panel());
    const row = (await screen.findByText(saved.content)).closest('li')!;
    expect(within(row).getByText(/Agent 记下 · 上次使用/)).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: '启用记忆' })).toBeChecked();
    expect(screen.getByRole('switch', { name: '导入 Claude Code 笔记' })).toBeChecked();
    expect(screen.getByText('已归档（1）')).toBeInTheDocument();
  });
});
