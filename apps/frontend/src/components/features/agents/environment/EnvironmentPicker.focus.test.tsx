// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import type { GlobalEnvironment } from '@/lib/api/environments';
import { DeferredEnvironmentDialog } from './DeferredEnvironmentDialog';
import { EnvironmentPicker } from './EnvironmentPicker';
import { held, press } from '@/test/heldRequest';
import { globalEnvironment, savedEnvironment } from '@/test/environments';

vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
vi.mock('@/lib/api/environments', () => ({
  cancelEnvironmentRun: vi.fn(),
  getEnvironmentHistory: vi.fn(),
  getEnvironmentRun: vi.fn(),
  getGlobalEnvironment: vi.fn(),
  importEnvironmentVariables: vi.fn(),
  listEnvironments: vi.fn(),
  previewEnvironmentImport: vi.fn(),
  restoreEnvironment: vi.fn(),
  saveEnvironment: vi.fn(),
  saveGlobalVariables: vi.fn(),
  suggestEnvironmentScript: vi.fn(),
  testEnvironment: vi.fn(),
}));
beforeAll(() => DeferredEnvironmentDialog.load());
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const globals = globalEnvironment({ revision: 2 });
const listed = {
  snapshots_enabled: false,
  globals,
  environments: [savedEnvironment({ revision: 4, is_default: true })],
};

function editAndClose(opener: HTMLElement, title: string) {
  press(opener);
  fireEvent.keyDown(screen.getByRole('dialog', { name: title }), { key: 'Escape' });
  expect(screen.queryByRole('dialog', { name: title })).toBeNull();
}

it('opens on the chosen environment, and gives focus back to + New while the list is read again', async () => {
  vi.mocked(listEnvironments).mockResolvedValue(listed);
  const change = vi.fn();
  const status = vi.fn();
  const picker = (open: boolean) => (
    <EnvironmentPicker
      repo="org/repo"
      open={open}
      onClose={vi.fn()}
      onChange={change}
      onStatusChange={status}
    />
  );
  const view = render(picker(false));
  await waitFor(() =>
    expect(change).toHaveBeenLastCalledWith(expect.objectContaining({ environment_id: 'env' })),
  );
  const load = vi.spyOn(DeferredEnvironmentDialog, 'load');
  view.rerender(picker(false));
  expect(load).not.toHaveBeenCalled();
  view.rerender(picker(true));
  // The editor's code is asked for before a reader can open it.
  expect(load).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('radio', { name: /Development/ })).toHaveFocus();

  const reread = held<typeof listed>();
  vi.mocked(listEnvironments).mockReturnValueOnce(reread.promise);
  const sent = change.mock.calls.length;
  const opener = screen.getByRole('button', { name: 'environment.new' });
  editAndClose(opener, 'environment.new');
  // The list is read again in place, so the button that opened the editor
  // stays enabled and has focus back. The task waits for the read.
  await waitFor(() => expect(opener).toHaveFocus());
  expect(opener).toBeEnabled();
  expect(listEnvironments).toHaveBeenCalledTimes(2);
  expect(status).toHaveBeenLastCalledWith('loading');
  await reread.answer(structuredClone(listed));
  expect(opener).toHaveFocus();
  expect(status).toHaveBeenLastCalledWith('ready');
  expect(change.mock.calls.slice(sent)).not.toContainEqual([null]);
  expect(change).toHaveBeenLastCalledWith(expect.objectContaining({ environment_id: 'env' }));
});

it('gives focus back to Edit global variables in a temporary workspace', async () => {
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globals);
  render(<EnvironmentPicker repo="org/repo" temporary open onClose={vi.fn()} onChange={vi.fn()} />);
  const opener = await screen.findByRole('button', { name: 'environment.editGlobals' });
  await waitFor(() => expect(opener).toBeEnabled());
  const reread = held<GlobalEnvironment>();
  vi.mocked(getGlobalEnvironment).mockReturnValueOnce(reread.promise);
  editAndClose(opener, 'environment.globalVariables');
  await waitFor(() => expect(opener).toHaveFocus());
  expect(opener).toBeEnabled();
  await reread.answer({ ...globals });
  expect(opener).toHaveFocus();
});
