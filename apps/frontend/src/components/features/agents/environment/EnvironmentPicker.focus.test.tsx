// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { getGlobalEnvironment, listEnvironments } from '@/lib/api/environments';
import type { EnvironmentConfig } from '@/lib/api/environments';
import { EnvironmentPicker } from './EnvironmentPicker';

// The real editor: it gives focus back, as it closes, to what had it on opening.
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
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const blank = { variables: [], setup_script: '', start_script: '', verify_script: '', actions: [] };
const globals: EnvironmentConfig = { ...blank, id: null, repo: null, name: 'Global', revision: 2 };
const listed = {
  globals,
  environments: [
    { ...blank, id: 'env', repo: 'org/repo', name: 'Development', revision: 4, is_default: true },
  ],
};

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((yes) => {
    resolve = yes;
  });
  return { promise, resolve };
}

/** Open the editor from `opener` as a keyboard user would, then close it with Escape. */
function editAndClose(opener: HTMLElement, title: string) {
  opener.focus();
  fireEvent.click(opener);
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
  view.rerender(picker(true));
  // As before, the picker opens on the chosen environment.
  expect(screen.getByRole('radio', { name: /Development/ })).toHaveFocus();

  const reread = deferred<typeof listed>();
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
  await act(async () => reread.resolve(structuredClone(listed)));
  expect(opener).toHaveFocus();
  expect(status).toHaveBeenLastCalledWith('ready');
  // The task kept its environment throughout.
  expect(change.mock.calls.slice(sent)).not.toContainEqual([null]);
  expect(change).toHaveBeenLastCalledWith(expect.objectContaining({ environment_id: 'env' }));
});

it('gives focus back to Edit global variables in a temporary workspace', async () => {
  vi.mocked(getGlobalEnvironment).mockResolvedValue(globals);
  render(<EnvironmentPicker repo="org/repo" temporary open onClose={vi.fn()} onChange={vi.fn()} />);
  const opener = await screen.findByRole('button', { name: 'environment.editGlobals' });
  await waitFor(() => expect(opener).toBeEnabled());
  const reread = deferred<EnvironmentConfig>();
  vi.mocked(getGlobalEnvironment).mockReturnValueOnce(reread.promise);
  editAndClose(opener, 'environment.globalVariables');
  await waitFor(() => expect(opener).toHaveFocus());
  expect(opener).toBeEnabled();
  await act(async () => reread.resolve({ ...globals }));
  expect(opener).toHaveFocus();
});
