// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { EnvironmentDialog } from './EnvironmentDialog';
import {
  getEnvironmentRun,
  importEnvironmentVariables,
  previewEnvironmentImport,
  saveEnvironment,
  saveGlobalVariables,
  suggestEnvironmentScript,
  testEnvironment,
} from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentRun } from '@/lib/api/environments';
import { setPageHidden } from '@/test/pageVisibility';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { globalEnvironment, savedEnvironment } from '@/test/environments';
vi.mock('@/components/providers', () => ({ useT: () => (key: string) => key }));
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
  setPageHidden(false);
  vi.useRealTimers();
  vi.clearAllMocks();
});

const config = savedEnvironment({ name: 'Dev' });
const globals = globalEnvironment();

function open(initial: EnvironmentConfig = config, onClose = vi.fn()) {
  render(
    <EnvironmentDialog initial={initial} globals={globals} onSaved={vi.fn()} onClose={onClose} />,
  );
  return onClose;
}

it('requires explicit Plain classification before importing a short value', async () => {
  vi.mocked(previewEnvironmentImport).mockResolvedValue({
    revision: 1,
    global_revision: 0,
    variables: [{ name: 'DEBUG', operation: 'add', secret: true, secret_allowed: false }],
  });
  vi.mocked(importEnvironmentVariables).mockResolvedValue({ ...config, revision: 2 });
  open();
  fireEvent.click(screen.getByRole('button', { name: 'environment.importEnv' }));
  fireEvent.change(screen.getByLabelText('environment.dotenv'), { target: { value: 'DEBUG=1' } });
  fireEvent.click(screen.getByRole('button', { name: 'environment.previewImport' }));
  const confirm = await screen.findByRole('button', { name: 'environment.confirmImportOne' });
  expect(confirm).toBeDisabled();
  expect(screen.getByRole('alert')).toHaveTextContent('environment.shortSecret');
  chooseOption(screen.getByLabelText('environment.type DEBUG'), 'environment.ordinary');
  expect(confirm).toBeEnabled();
  fireEvent.click(confirm);
  await waitFor(() =>
    expect(importEnvironmentVariables).toHaveBeenCalledWith('env', 1, 0, 'DEBUG=1', ['DEBUG']),
  );
  expect(saveEnvironment).not.toHaveBeenCalled();
});

it('saves a new environment before previewing an import into it', async () => {
  vi.mocked(saveEnvironment).mockResolvedValue({ ...config, id: 'created' });
  vi.mocked(previewEnvironmentImport).mockResolvedValue({
    revision: 1,
    global_revision: 0,
    variables: [],
  });
  open({ ...config, id: null, name: 'Fresh', revision: 0 });
  fireEvent.click(screen.getByRole('button', { name: 'environment.importEnv' }));
  expect(screen.getByText('environment.importSavesFirst')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('environment.dotenv'), { target: { value: 'A=1' } });
  fireEvent.click(screen.getByRole('button', { name: 'environment.previewImport' }));
  await waitFor(() => expect(previewEnvironmentImport).toHaveBeenCalledWith('created', 1, 'A=1'));
  expect(saveEnvironment).toHaveBeenCalledOnce();
});

it.each([
  ['an environment', config, ['env', 1, 5]],
  ['the global variables', { ...globals, id: 'global', revision: 4 }, [null, 5, 5]],
])(
  'imports into %s once it is previewed again after the global variables changed elsewhere',
  async (_, initial, [id, revision, globalRevision]) => {
    const variables = [{ name: 'REGION', operation: 'add', secret: false, secret_allowed: true }];
    const previewed = (globals: number) => ({
      revision: initial.repo === null ? globals : 1,
      global_revision: globals,
      variables,
    });
    vi.mocked(previewEnvironmentImport)
      .mockResolvedValueOnce(previewed(4))
      .mockResolvedValueOnce(previewed(5));
    vi.mocked(importEnvironmentVariables)
      .mockRejectedValueOnce(new Error('Global variables changed; preview the import again'))
      .mockResolvedValueOnce({ ...config, revision: 2 });
    open(initial);
    fireEvent.click(screen.getByRole('button', { name: 'environment.importEnv' }));
    fireEvent.change(screen.getByLabelText('environment.dotenv'), {
      target: { value: 'REGION=east' },
    });
    const preview = screen.getByRole('button', { name: 'environment.previewImport' });
    fireEvent.click(preview);
    fireEvent.click(await screen.findByRole('button', { name: 'environment.confirmImportOne' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('preview the import again');

    fireEvent.click(preview);
    await waitFor(() => expect(preview).toHaveAttribute('aria-disabled', 'false'));
    fireEvent.click(screen.getByRole('button', { name: 'environment.confirmImportOne' }));
    await waitFor(() => expect(importEnvironmentVariables).toHaveBeenCalledTimes(2));
    expect(importEnvironmentVariables).toHaveBeenLastCalledWith(
      id,
      revision,
      globalRevision,
      'REGION=east',
      ['REGION'],
    );
  },
);

it('asks before discarding unsaved changes', async () => {
  const onClose = open();
  fireEvent.change(screen.getByPlaceholderText('environment.namePlaceholder'), {
    target: { value: 'Renamed' },
  });
  expect(screen.getByRole('status')).toHaveTextContent('environment.unsaved');
  fireEvent.click(screen.getAllByRole('button', { name: 'environment.close' }).at(-1)!);
  expect(onClose).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'environment.keepEditing' }));
  expect(screen.getByPlaceholderText('environment.namePlaceholder')).toHaveValue('Renamed');
  fireEvent.keyDown(window, { key: 'Escape' });
  fireEvent.click(screen.getByRole('button', { name: 'environment.discard' }));
  expect(onClose).toHaveBeenCalledOnce();
});

it('closes at once when nothing has changed', () => {
  const onClose = open();
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(onClose).toHaveBeenCalledOnce();
});

it('names what a new environment is missing instead of saving it', async () => {
  open({ ...config, id: null, repo: '', name: '', revision: 0 });
  fireEvent.click(screen.getByRole('button', { name: 'environment.save' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('environment.nameRequired');
  fireEvent.change(screen.getByPlaceholderText('environment.namePlaceholder'), {
    target: { value: 'Dev' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'environment.save' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('environment.repositoryRequired');
  expect(saveEnvironment).not.toHaveBeenCalled();
});

it('saves pending edits, then tests that version and shows its progress', async () => {
  vi.mocked(saveEnvironment).mockResolvedValue({ ...config, revision: 2, setup_script: 'npm ci' });
  vi.mocked(testEnvironment).mockResolvedValue({
    id: 'run',
    state: 'running',
    steps: [{ phase: 'setup', state: 'running', output: 'installing' }],
    base_sha: 'abcdef0123456789',
  });
  open();
  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.scripts' }));
  fireEvent.change(screen.getByLabelText('environment.installScript'), {
    target: { value: 'npm ci' },
  });
  fireEvent.change(screen.getByLabelText('environment.updateScript'), {
    target: { value: 'npm run generate' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'environment.saveAndTest' }));
  await waitFor(() => expect(testEnvironment).toHaveBeenCalledWith('env', 2, 0));
  expect(vi.mocked(saveEnvironment).mock.calls[0][0]).toMatchObject({
    setup_script: 'npm ci',
    update_script: 'npm run generate',
  });
  expect(screen.getByRole('tab', { name: 'environment.tab.test' })).toHaveAttribute(
    'aria-selected',
    'true',
  );
  expect(screen.getAllByText('environment.state.running').length).toBeGreaterThan(0);
  expect(screen.getByText('environment.phase.setup')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'environment.cancelTest' })).toBeInTheDocument();
});

const running: EnvironmentRun = { id: 'run', state: 'running', steps: [], base_sha: 'abc' };

async function startTest() {
  vi.useFakeTimers();
  const answers: ((run: EnvironmentRun) => void)[] = [];
  vi.mocked(testEnvironment).mockResolvedValue(running);
  vi.mocked(getEnvironmentRun).mockImplementation(
    () => new Promise((resolve) => answers.push(resolve)),
  );
  open();
  await act(async () =>
    fireEvent.click(screen.getByRole('button', { name: 'environment.runTest' })),
  );
  return async (run = running) => act(async () => answers.at(-1)!(run));
}

it('cancels the read the page is hidden during, and reads the run once on return', async () => {
  await startTest();
  const signals: (AbortSignal | undefined)[] = [];
  vi.mocked(getEnvironmentRun).mockImplementation(
    (_id, signal) =>
      new Promise((_resolve, reject) => {
        signals.push(signal);
        signal?.addEventListener('abort', () => reject(new DOMException('', 'AbortError')));
      }),
  );
  await act(async () => vi.advanceTimersByTimeAsync(1_000));
  act(() => setPageHidden(true));
  expect(signals.map((signal) => signal?.aborted)).toEqual([true]);
  vi.mocked(getEnvironmentRun).mockResolvedValue({ ...running, state: 'paused' });
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(getEnvironmentRun).toHaveBeenCalledOnce();
  await act(async () => setPageHidden(false));
  expect(getEnvironmentRun).toHaveBeenCalledTimes(2);
  expect(screen.getAllByText('environment.state.paused').length).toBeGreaterThan(0);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  await act(async () => vi.advanceTimersByTimeAsync(999));
  expect(getEnvironmentRun).toHaveBeenCalledTimes(2);
});

it('drops a late answer to a read the page was hidden during, and reads once more', async () => {
  const answer = await startTest();
  // One read at a time: a read still out holds back the next.
  await act(async () => vi.advanceTimersByTimeAsync(10_000));
  expect(getEnvironmentRun).toHaveBeenCalledOnce();
  act(() => setPageHidden(true));
  act(() => setPageHidden(false));
  expect(getEnvironmentRun).toHaveBeenCalledOnce();
  await answer({ ...running, state: 'paused' });
  expect(getEnvironmentRun).toHaveBeenCalledTimes(2);
  expect(screen.queryByText('environment.state.paused')).not.toBeInTheDocument();
  await answer({ ...running, state: 'suspended' });
  expect(screen.getAllByText('environment.state.suspended').length).toBeGreaterThan(0);
  await act(async () => vi.advanceTimersByTimeAsync(999));
  expect(getEnvironmentRun).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(getEnvironmentRun).toHaveBeenCalledTimes(3);
});

it('offers each lockfile suggestion to choose instead of reporting them as an error', async () => {
  vi.mocked(suggestEnvironmentScript).mockResolvedValue({
    suggestions: [
      { file: 'package-lock.json', script: 'npm ci' },
      { file: 'uv.lock', script: 'uv sync --frozen' },
    ],
  });
  open();
  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.scripts' }));
  fireEvent.click(screen.getByRole('button', { name: 'environment.suggestScript' }));
  const choice = (await screen.findByText('uv sync --frozen')).closest('li')!;
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  fireEvent.click(within(choice).getByRole('button', { name: 'environment.useSuggestion' }));
  expect(screen.getByLabelText('environment.installScript')).toHaveValue('uv sync --frozen');
});

it.each([
  ['environment.installScript', 'setup_script'],
  ['environment.updateScript', 'update_script'],
  ['environment.startScript', 'start_script'],
  ['environment.verifyScript', 'verify_script'],
])('keeps all of a script too long to save, and says so: %s', async (label, field) => {
  vi.mocked(saveEnvironment).mockResolvedValue({ ...config, revision: 2 });
  open();
  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.scripts' }));
  const box = screen.getByLabelText(label);
  // The browser would cut what is pasted to it, without a word.
  expect(box).not.toHaveAttribute('maxLength');
  fireEvent.change(box, { target: { value: 'x'.repeat(8001) } });
  expect(box).toHaveValue('x'.repeat(8001));
  expect(box).toBeInvalid();
  expect(box).toHaveAccessibleDescription(/environment\.scriptTooLong/);

  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.variables' }));
  fireEvent.click(screen.getByRole('button', { name: 'environment.save' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('environment.scriptTooLong');
  expect(saveEnvironment).not.toHaveBeenCalled();
  expect(screen.getByRole('tab', { name: 'environment.tab.scripts' })).toHaveAttribute(
    'aria-selected',
    'true',
  );

  // The service counts characters: an emoji is one.
  const longest = `${'x'.repeat(7999)}🚀`;
  fireEvent.change(screen.getByLabelText(label), { target: { value: longest } });
  expect(screen.getByLabelText(label)).toBeValid();
  fireEvent.click(screen.getByRole('button', { name: 'environment.save' }));
  await waitFor(() => expect(saveEnvironment).toHaveBeenCalledOnce());
  expect(vi.mocked(saveEnvironment).mock.calls[0][0]).toMatchObject({ [field]: longest });
});

it('edits global variables without repository sections', async () => {
  vi.mocked(saveGlobalVariables).mockResolvedValue({ ...globals, id: 'global', revision: 1 });
  open(globals);
  expect(screen.queryByRole('tablist')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'environment.saveAndTest' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: /environment.addVariable/ }));
  fireEvent.change(screen.getByLabelText('environment.variableName'), {
    target: { value: 'API_URL' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'environment.save' }));
  await waitFor(() =>
    expect(saveGlobalVariables).toHaveBeenCalledWith(0, [
      expect.objectContaining({ name: 'API_URL', operation: 'replace' }),
    ]),
  );
  expect(await screen.findByRole('status')).toHaveTextContent('environment.savedGlobal');
});

const platform = { id: 'team-1', name: 'Platform' };

it('opens a team environment you may not change read-only, and still tests it', async () => {
  vi.mocked(testEnvironment).mockResolvedValue({
    id: 'run',
    state: 'running',
    steps: [],
    base_sha: 'abcdef0123456789',
  });
  open({
    ...config,
    team: platform,
    can_edit: false,
    variables: [{ name: 'REGION', secret: false, phase: 'both', value: 'east' }],
  });
  expect(screen.getByText('environment.teamReadOnly')).toBeInTheDocument();
  expect(screen.getByText('environment.teamSecrets')).toBeInTheDocument();
  expect(screen.getByPlaceholderText('environment.namePlaceholder')).toBeDisabled();
  expect(screen.getByDisplayValue('east')).toBeDisabled();
  expect(screen.getByRole('button', { name: 'environment.removeVariable' })).toBeDisabled();
  expect(screen.getByRole('button', { name: /environment.addVariable/ })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'environment.save' })).toBeNull();
  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.scripts' }));
  expect(screen.getByLabelText('environment.installScript')).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'environment.runTest' }));
  await waitFor(() => expect(testEnvironment).toHaveBeenCalledWith('env', 1, 0));
  expect(saveEnvironment).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: 'environment.cancelTest' })).toBeEnabled();
});

it('creates an environment for a team you administer when you choose it', async () => {
  vi.mocked(saveEnvironment).mockResolvedValue({
    ...config,
    id: 'created',
    team: platform,
    can_edit: true,
  });
  render(
    <EnvironmentDialog
      initial={{ ...config, id: null, name: '', revision: 0 }}
      globals={{
        ...globals,
        variables: [{ name: 'MINE', secret: false, phase: 'both', value: '1' }],
      }}
      teams={[platform]}
      onSaved={vi.fn()}
      onClose={vi.fn()}
    />,
  );
  expect(screen.getByText('MINE')).toBeInTheDocument();
  const owner = screen.getByLabelText('environment.owner');
  expect(optionNames(owner)).toEqual(['environment.ownerSelf', 'environment.ownerTeam']);
  chooseOption(owner, 'environment.ownerTeam');
  expect(screen.getByText('environment.teamNew')).toBeInTheDocument();
  expect(screen.getByText('environment.teamSecrets')).toBeInTheDocument();
  expect(screen.queryByText('MINE')).toBeNull();
  fireEvent.change(screen.getByPlaceholderText('environment.namePlaceholder'), {
    target: { value: 'Shared' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'environment.save' }));
  await waitFor(() =>
    expect(vi.mocked(saveEnvironment).mock.calls[0][0]).toMatchObject({
      name: 'Shared',
      team: platform,
    }),
  );
  expect(screen.queryByLabelText('environment.owner')).toBeNull();
  expect(screen.getByText('environment.teamShared')).toBeInTheDocument();
});
