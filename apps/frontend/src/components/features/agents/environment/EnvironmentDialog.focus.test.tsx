// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, expect, it, vi } from 'vitest';
import {
  cancelEnvironmentRun,
  getEnvironmentHistory,
  getEnvironmentRun,
  importEnvironmentVariables,
  previewEnvironmentImport,
  restoreEnvironment,
  saveEnvironment,
  suggestEnvironmentScript,
  testEnvironment,
} from '@/lib/api/environments';
import type { EnvironmentRun, SavedEnvironment } from '@/lib/api/environments';
import { EnvironmentDialog } from './EnvironmentDialog';
import { expectWaiting, held, press } from '@/test/heldRequest';
import { environmentRun, globalEnvironment, savedEnvironment } from '@/test/environments';

type ImportPreview = Awaited<ReturnType<typeof previewEnvironmentImport>>;

vi.mock('@/components/providers', () => ({
  useT: () => (key: string) => key,
  useLocale: () => ({ locale: 'zh-CN' }),
}));
vi.mock('@/lib/api/environments', () => ({
  cancelEnvironmentRun: vi.fn(),
  getEnvironmentHistory: vi.fn(),
  getEnvironmentRun: vi.fn(),
  importEnvironmentVariables: vi.fn(),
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

const config = savedEnvironment({ name: 'Dev' });
const globals = globalEnvironment();

function Page() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        open editor
      </button>
      {open ? (
        <EnvironmentDialog
          initial={config}
          globals={globals}
          onSaved={() => {}}
          onClose={() => setOpen(false)}
        />
      ) : null}
    </>
  );
}

function edit() {
  render(<Page />);
  const opener = screen.getByRole('button', { name: 'open editor' });
  press(opener);
  fireEvent.change(screen.getByPlaceholderText('environment.namePlaceholder'), {
    target: { value: 'Renamed' },
  });
  return { opener, save: screen.getByRole('button', { name: 'environment.save' }) };
}

it('keeps focus on Save while it saves, and when the save is refused', async () => {
  let refuse!: (cause: Error) => void;
  vi.mocked(saveEnvironment).mockReturnValueOnce(
    new Promise((_resolve, reject) => {
      refuse = reject;
    }),
  );
  const { save } = edit();
  press(save);
  expectWaiting(save, saveEnvironment);

  await act(async () => refuse(new Error('Someone changed it first')));
  expect(screen.getByRole('alert')).toHaveTextContent('Someone changed it first');
  expect(save).toHaveAttribute('aria-disabled', 'false');
  expect(save).toHaveFocus();

  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.actions' }));
  fireEvent.click(screen.getByRole('button', { name: 'environment.addAction' }));
  press(save);
  await waitFor(() =>
    expect(screen.getByRole('alert')).toHaveTextContent('environment.actionNameRequired'),
  );
  expect(save).toHaveFocus();
  expect(saveEnvironment).toHaveBeenCalledOnce();
});

it('stays open once saved, with focus on Save and nothing left to save', async () => {
  vi.mocked(saveEnvironment).mockImplementation(async (value) => ({
    ...config,
    ...value,
    id: config.id,
    revision: 2,
    variables: [],
  }));
  const { opener, save } = edit();
  press(save);
  expect(await screen.findByText('environment.savedForNew')).toBeInTheDocument();
  expect(save).toHaveFocus();
  expect(save).toHaveAttribute('aria-disabled', 'true');
  expect(save).toBeEnabled();
  fireEvent.click(save);
  expect(saveEnvironment).toHaveBeenCalledOnce();

  fireEvent.keyDown(save, { key: 'Escape' });
  expect(screen.queryByRole('dialog')).toBeNull();
  // The dialog gives focus back as its effects are cleaned up, which may come
  // a moment after it has left the page.
  await waitFor(() => expect(opener).toHaveFocus());
});

it('keeps focus on Save & test while it saves and while the test runs', async () => {
  const running = environmentRun({ state: 'running', base_sha: 'abc' });
  const started = held<EnvironmentRun>();
  vi.mocked(saveEnvironment).mockImplementation(async (value) => ({
    ...config,
    ...value,
    id: config.id,
    variables: [],
  }));
  vi.mocked(testEnvironment).mockReturnValueOnce(started.promise);
  vi.mocked(getEnvironmentRun).mockResolvedValue(running);
  edit();
  const test = screen.getByRole('button', { name: 'environment.saveAndTest' });
  press(test);
  await waitFor(() => expect(testEnvironment).toHaveBeenCalledOnce());
  expectWaiting(test);
  await started.answer(running);
  expect(test).toHaveTextContent('environment.runTest');
  expectWaiting(test);
  expect(testEnvironment).toHaveBeenCalledOnce();
});

it('gives focus to Run test once Cancel test has stopped the run', async () => {
  const running = environmentRun({ state: 'running', base_sha: 'abc' });
  const cancelled = { ...running, state: 'cancelled' as const };
  vi.mocked(saveEnvironment).mockImplementation(async (value) => ({
    ...config,
    ...value,
    id: config.id,
    variables: [],
  }));
  vi.mocked(testEnvironment).mockResolvedValueOnce(running);
  vi.mocked(getEnvironmentRun).mockResolvedValue(running);
  vi.mocked(cancelEnvironmentRun).mockResolvedValueOnce(cancelled);
  edit();
  press(screen.getByRole('button', { name: 'environment.saveAndTest' }));
  const cancel = await screen.findByRole('button', { name: 'environment.cancelTest' });
  vi.mocked(getEnvironmentRun).mockResolvedValue(cancelled);
  press(cancel);
  await waitFor(() => expect(cancel).not.toBeInTheDocument());
  expect(screen.getByRole('button', { name: 'environment.runTest' })).toHaveFocus();
});

it('keeps focus on Preview and Import while they are sent, then returns it to Import .env', async () => {
  const previewed = held<ImportPreview>();
  const imported = held<SavedEnvironment>();
  vi.mocked(previewEnvironmentImport).mockReturnValueOnce(previewed.promise);
  vi.mocked(importEnvironmentVariables).mockReturnValueOnce(imported.promise);
  render(<Page />);
  press(screen.getByRole('button', { name: 'open editor' }));
  const toggle = screen.getByRole('button', { name: 'environment.importEnv' });
  fireEvent.click(toggle);
  fireEvent.change(screen.getByLabelText('environment.dotenv'), {
    target: { value: 'API_URL=https://example.com' },
  });
  const preview = screen.getByRole('button', { name: 'environment.previewImport' });
  press(preview);
  expectWaiting(preview);
  expect(previewEnvironmentImport).toHaveBeenCalledOnce();
  const variable = {
    name: 'API_URL',
    operation: 'add' as const,
    phase: 'both' as const,
    secret: false,
    secret_allowed: true,
  };
  await previewed.answer({ revision: 1, global_revision: 0, variables: [variable] });
  expect(preview).toHaveFocus();

  const importing = screen.getByRole('button', { name: 'environment.confirmImportOne' });
  press(importing);
  expectWaiting(importing);
  await waitFor(() => expect(importEnvironmentVariables).toHaveBeenCalledOnce());
  expect(importing).toHaveFocus();
  await imported.answer({ ...config, revision: 2 });
  expect(screen.queryByLabelText('environment.dotenv')).toBeNull();
  expect(toggle).toHaveFocus();
});

it('keeps focus on Suggest while it is asked', async () => {
  const suggested = held<Awaited<ReturnType<typeof suggestEnvironmentScript>>>();
  vi.mocked(suggestEnvironmentScript).mockReturnValueOnce(suggested.promise);
  render(<Page />);
  press(screen.getByRole('button', { name: 'open editor' }));
  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.scripts' }));
  const suggest = screen.getByRole('button', { name: 'environment.suggestScript' });
  press(suggest);
  expectWaiting(suggest);
  expect(suggestEnvironmentScript).toHaveBeenCalledOnce();
  await suggested.answer({ commit: 'abc', suggestions: [] });
  expect(suggest).toHaveFocus();
  expect(suggest).toHaveAttribute('aria-disabled', 'false');
});

it('moves focus into the restore confirmation and back, and keeps it on Yes, restore', async () => {
  const restored = held<SavedEnvironment>();
  vi.mocked(getEnvironmentHistory).mockResolvedValue({
    versions: [
      { ...config, changes: [], created_at: config.updated_at },
      { ...config, changes: [], created_at: config.updated_at, revision: 0, name: 'Old' },
    ],
  });
  vi.mocked(restoreEnvironment).mockReturnValueOnce(restored.promise);
  render(<Page />);
  press(screen.getByRole('button', { name: 'open editor' }));
  const history = screen.getByRole('tab', { name: 'environment.tab.history' });
  fireEvent.click(history);
  const restore = await screen.findByRole('button', { name: 'environment.restore' });
  restore.closest('details')!.open = true;
  press(restore);
  expect(screen.getByRole('button', { name: 'environment.confirmRestore' })).toHaveFocus();
  press(screen.getByRole('button', { name: 'environment.cancel' }));
  expect(screen.getByRole('button', { name: 'environment.restore' })).toHaveFocus();

  press(screen.getByRole('button', { name: 'environment.restore' }));
  const yes = screen.getByRole('button', { name: 'environment.confirmRestore' });
  press(yes);
  expectWaiting(yes);
  expect(restoreEnvironment).toHaveBeenCalledOnce();
  await restored.answer({ ...config, revision: 2 });
  expect(history).toHaveFocus();
});
