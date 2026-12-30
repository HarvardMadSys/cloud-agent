// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import {
  AppRouterContext,
  type AppRouterInstance,
} from 'next/dist/shared/lib/app-router-context.shared-runtime';
import { RouterContext } from 'next/dist/shared/lib/router-context.shared-runtime';
import type { NextRouter } from 'next/router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { EnvironmentDialog } from './EnvironmentDialog';
import {
  getEnvironmentHistory,
  getEnvironmentRun,
  getGlobalEnvironment,
  importEnvironmentVariables,
  previewEnvironmentImport,
  restoreEnvironment,
  saveEnvironment,
  saveGlobalVariables,
  suggestEnvironmentScript,
  testEnvironment,
} from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentRun, SavedEnvironment } from '@/lib/api/environments';
import { setPageHidden } from '@/test/pageVisibility';
import { chooseOption, optionNames } from '@/components/ui/__tests__/select';
import { setBrowserLocale } from '@/test/browserLocale';
import {
  environmentRun,
  globalEnvironment,
  savedEnvironment,
  savedVariable,
} from '@/test/environments';
import { APIError } from '@/lib/utils/errors';
import { expectReady, held } from '@/test/heldRequest';
vi.mock('@/components/providers', () => ({
  useT: () => (key: string) => key,
  useLocale: () => ({ locale: 'zh-CN' }),
}));
vi.mock('@/lib/api/environments', () => ({
  cancelEnvironmentRun: vi.fn(),
  getEnvironmentHistory: vi.fn(),
  getEnvironmentRun: vi.fn(),
  getGlobalEnvironment: vi.fn(),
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
    variables: [
      { name: 'DEBUG', operation: 'add', phase: 'both', secret: true, secret_allowed: false },
    ],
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
  expectReady(confirm);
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
    const variables = [
      {
        name: 'REGION',
        operation: 'add' as const,
        phase: 'both' as const,
        secret: false,
        secret_allowed: true,
      },
    ];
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
  vi.mocked(testEnvironment).mockResolvedValue(
    environmentRun({
      state: 'running',
      steps: [{ phase: 'setup', state: 'running', output: 'installing' }],
      base_sha: 'abcdef0123456789',
    }),
  );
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

describe('a test refused because something was saved elsewhere', () => {
  const refused = new APIError('environment_changed', 'Environment version changed', 409);
  // No newer version that the dialog could move to.
  beforeEach(() => void vi.mocked(getEnvironmentHistory).mockResolvedValue({ versions: [] }));

  it('runs with the global variables of now', async () => {
    vi.mocked(testEnvironment)
      .mockRejectedValueOnce(refused)
      .mockResolvedValue(environmentRun({ state: 'succeeded' }));
    vi.mocked(getGlobalEnvironment).mockResolvedValue({ ...globals, revision: 1 });
    open();
    fireEvent.click(screen.getByRole('button', { name: 'environment.runTest' }));
    await waitFor(() => expect(testEnvironment).toHaveBeenLastCalledWith('env', 1, 1));
    expect(await screen.findAllByText('environment.state.succeeded')).not.toHaveLength(0);
    expect(screen.queryByRole('alert')).toBeNull();
    // It is not marked as the test of an older version, and the next one needs no second attempt.
    expect(screen.queryByText('environment.olderTest')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'environment.runTest' }));
    await waitFor(() => expect(testEnvironment).toHaveBeenCalledTimes(3));
    expect(testEnvironment).toHaveBeenLastCalledWith('env', 1, 1);
  });

  it('asks to open the environment again when that is what changed', async () => {
    vi.mocked(testEnvironment).mockRejectedValueOnce(refused);
    vi.mocked(getGlobalEnvironment).mockResolvedValue(globals);
    open();
    fireEvent.click(screen.getByRole('button', { name: 'environment.runTest' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('environment.changedElsewhere');
    expect(testEnvironment).toHaveBeenCalledOnce();
  });

  it('says the same when the second attempt is refused too', async () => {
    vi.mocked(testEnvironment).mockImplementation(async () => {
      throw new APIError('environment_changed', 'Environment version changed', 409);
    });
    vi.mocked(getGlobalEnvironment).mockResolvedValue({ ...globals, revision: 1 });
    open();
    fireEvent.click(screen.getByRole('button', { name: 'environment.runTest' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('environment.changedElsewhere');
    expect(testEnvironment).toHaveBeenCalledTimes(2);
  });
});

const running = environmentRun({ state: 'running', base_sha: 'abc' });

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
  vi.mocked(getEnvironmentRun).mockResolvedValue({ ...running, state: 'queued' });
  await act(async () => vi.advanceTimersByTimeAsync(60_000));
  expect(getEnvironmentRun).toHaveBeenCalledOnce();
  await act(async () => setPageHidden(false));
  expect(getEnvironmentRun).toHaveBeenCalledTimes(2);
  expect(screen.getAllByText('environment.state.queued').length).toBeGreaterThan(0);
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
  await answer({ ...running, state: 'queued' });
  expect(getEnvironmentRun).toHaveBeenCalledTimes(2);
  expect(screen.queryByText('environment.state.queued')).not.toBeInTheDocument();
  await answer({ ...running, state: 'queued' });
  expect(screen.getAllByText('environment.state.queued').length).toBeGreaterThan(0);
  await act(async () => vi.advanceTimersByTimeAsync(999));
  expect(getEnvironmentRun).toHaveBeenCalledTimes(2);
  await act(async () => vi.advanceTimersByTimeAsync(1));
  expect(getEnvironmentRun).toHaveBeenCalledTimes(3);
});

it('offers each lockfile suggestion to choose instead of reporting them as an error', async () => {
  vi.mocked(suggestEnvironmentScript).mockResolvedValue({
    commit: 'abc',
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
  vi.mocked(saveGlobalVariables).mockResolvedValue(
    savedEnvironment({ id: 'global', repo: null, name: 'Global', revision: 1 }),
  );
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
  vi.mocked(testEnvironment).mockResolvedValue(
    environmentRun({ state: 'running', base_sha: 'abcdef0123456789' }),
  );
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

it('dates a version in the app’s language, not the browser’s', async () => {
  setBrowserLocale('de-DE');
  const created_at = '2026-12-22T19:05:09Z';
  vi.mocked(getEnvironmentHistory).mockResolvedValue({
    versions: [{ ...config, changes: [], created_at }],
  });
  open();
  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.history' }));
  expect(
    await screen.findByText(new Date(created_at).toLocaleString('zh-Hans')),
  ).toBeInTheDocument();
  vi.restoreAllMocks();
});

describe('a history longer than the versions the server answers with', () => {
  const versions = (...revisions: number[]) => ({
    versions: revisions.map((revision) => ({
      ...config,
      changes: [],
      created_at: config.updated_at,
      revision,
    })),
  });
  const olderButton = () => screen.queryByRole('button', { name: 'environment.olderVersions' });
  const openHistory = async (initial: Partial<EnvironmentConfig>) => {
    open({ ...config, revision: 5, ...initial });
    fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.history' }));
    await waitFor(() => expect(olderButton()).toBeInTheDocument());
  };

  it('shows the older ones when asked, down to the first', async () => {
    vi.mocked(getEnvironmentHistory)
      .mockResolvedValueOnce(versions(5, 4))
      .mockResolvedValueOnce(versions(3, 2))
      .mockResolvedValueOnce(versions(1));
    await openHistory({});
    fireEvent.click(olderButton()!);
    await waitFor(() => expect(screen.getAllByText('environment.versionLabel')).toHaveLength(4));
    expect(getEnvironmentHistory).toHaveBeenLastCalledWith('env', false, 4);
    fireEvent.click(olderButton()!);
    await waitFor(() => expect(screen.getAllByText('environment.versionLabel')).toHaveLength(5));
    expect(getEnvironmentHistory).toHaveBeenLastCalledWith('env', false, 2);
    expect(olderButton()).toBeNull();
  });

  it('keeps what it shows and says why when the older ones cannot be read', async () => {
    vi.mocked(getEnvironmentHistory)
      .mockResolvedValueOnce(versions(5, 4))
      .mockRejectedValueOnce(new APIError('unavailable', 'Try again', 503));
    await openHistory({});
    fireEvent.click(olderButton()!);
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again');
    expect(screen.getAllByText('environment.versionLabel')).toHaveLength(2);
    expectReady(olderButton()!);
  });

  it('shows them to a member who may not change the environment, and restores none', async () => {
    vi.mocked(getEnvironmentHistory)
      .mockResolvedValueOnce(versions(5, 4))
      .mockResolvedValueOnce(versions(3));
    await openHistory({ team: platform, can_edit: false });
    expect(olderButton()).toBeEnabled();
    for (const restore of screen.getAllByText('environment.restore'))
      expect(restore.closest('button')).toBeDisabled();
  });
});

describe('typing while a request is out', () => {
  const name = () => screen.getByPlaceholderText('environment.namePlaceholder');
  const type = (value: string) => fireEvent.change(name(), { target: { value } });
  const press = (label: string) =>
    fireEvent.click(screen.getByRole('button', { name: `environment.${label}` }));
  const plain = (variable: string, value: string) => savedVariable({ name: variable, value });
  const valueOf = (variable: string) => screen.queryByLabelText(`environment.value ${variable}`);
  /** The button pressed is busy; Save, unless it is that one, only waits. */
  function expectBusy(label: string) {
    const button = (name: string) => screen.getByRole('button', { name: `environment.${name}` });
    expect(button(label)).toHaveAttribute('aria-busy', 'true');
    if (label !== 'save') {
      expect(button('save')).toHaveAttribute('aria-disabled', 'true');
      expect(button('save')).not.toHaveAttribute('aria-busy', 'true');
    }
  }
  /** The request `press('save')` sends once the held one has answered. */
  async function savedNext() {
    vi.mocked(saveEnvironment).mockClear().mockResolvedValue(config);
    expect(screen.getByText('environment.unsaved')).toBeInTheDocument();
    press('save');
    await waitFor(() => expect(saveEnvironment).toHaveBeenCalledOnce());
    return vi.mocked(saveEnvironment).mock.calls[0][0];
  }

  it('keeps the text over a save, and saves it as the next version', async () => {
    const answer = held<SavedEnvironment>();
    vi.mocked(saveEnvironment).mockReturnValueOnce(answer.promise);
    open({ ...config, id: null, revision: 0 });
    type('First');
    press('save');
    expectBusy('save');
    type('First and more');
    await answer.answer({ ...config, name: 'First', id: 'created', revision: 1 });
    expect(name()).toHaveValue('First and more');
    expect(await savedNext()).toMatchObject({ id: 'created', revision: 1, name: 'First and more' });
  });

  it('edits the variables as they were saved', async () => {
    const answer = held<SavedEnvironment>();
    vi.mocked(saveEnvironment).mockReturnValueOnce(answer.promise);
    open({ ...config, variables: [plain('KEPT', '1'), plain('CHANGED', '1')] });
    press('addVariable');
    fireEvent.change(screen.getByLabelText('environment.variableName'), {
      target: { value: 'ADDED' },
    });
    fireEvent.change(valueOf('ADDED')!, { target: { value: 'secret value' } });
    press('save');
    fireEvent.change(valueOf('CHANGED')!, { target: { value: '2' } });
    fireEvent.click(screen.getAllByRole('button', { name: 'environment.removeVariable' }).at(-1)!);
    await answer.answer({
      ...config,
      revision: 2,
      variables: [
        plain('KEPT', '1'),
        plain('CHANGED', '1'),
        { ...plain('ADDED', ''), secret: true },
      ],
    });
    expect(valueOf('CHANGED')).toHaveValue('2');
    expect(valueOf('ADDED')).toBeNull();
    // The row dropped from the form is a saved variable by now.
    expect((await savedNext()).variables).toMatchObject([
      { name: 'KEPT', operation: 'keep' },
      { name: 'CHANGED', operation: 'replace', value: '2' },
      { name: 'ADDED', operation: 'remove', original_name: 'ADDED' },
    ]);
  });

  it('keeps a value typed back to what it was before the save', async () => {
    const answer = held<SavedEnvironment>();
    vi.mocked(saveEnvironment).mockReturnValueOnce(answer.promise);
    open({ ...config, variables: [plain('MODE', 'old')] });
    fireEvent.change(valueOf('MODE')!, { target: { value: 'new' } });
    press('save');
    fireEvent.change(valueOf('MODE')!, { target: { value: 'old' } });
    await answer.answer({ ...config, revision: 2, variables: [plain('MODE', 'new')] });
    expect(valueOf('MODE')).toHaveValue('old');
    expect((await savedNext()).variables).toMatchObject([
      { name: 'MODE', operation: 'replace', value: 'old' },
    ]);
  });

  it('keeps the text over the save before a test, which runs the saved version', async () => {
    const answer = held<SavedEnvironment>();
    vi.mocked(saveEnvironment).mockReturnValueOnce(answer.promise);
    vi.mocked(testEnvironment).mockReturnValue(new Promise(() => {}));
    open();
    type('First');
    press('saveAndTest');
    type('First and more');
    await answer.answer({ ...config, name: 'First', revision: 2 });
    expect(testEnvironment).toHaveBeenCalledWith('env', 2, 0);
    expect(name()).toHaveValue('First and more');
    expect(screen.getByText('environment.unsaved')).toBeInTheDocument();
  });

  it('keeps the text over an import, beside the variables it adds', async () => {
    const answer = held<SavedEnvironment>();
    vi.mocked(previewEnvironmentImport).mockResolvedValue({
      revision: 1,
      global_revision: 0,
      variables: [
        { name: 'DEBUG', operation: 'add', phase: 'both', secret: false, secret_allowed: true },
      ],
    });
    vi.mocked(importEnvironmentVariables).mockReturnValue(answer.promise);
    open();
    press('importEnv');
    fireEvent.change(screen.getByLabelText('environment.dotenv'), { target: { value: 'DEBUG=1' } });
    press('previewImport');
    fireEvent.click(await screen.findByRole('button', { name: 'environment.confirmImportOne' }));
    await waitFor(() => expect(importEnvironmentVariables).toHaveBeenCalledOnce());
    expectBusy('confirmImportOne');
    type('Renamed');
    await answer.answer({ ...config, revision: 2, variables: [plain('DEBUG', '1')] });
    expect(name()).toHaveValue('Renamed');
    expect(valueOf('DEBUG')).toHaveValue('1');
    expect(await savedNext()).toMatchObject({ revision: 2, name: 'Renamed' });
  });

  it('keeps the text over a restore, beside the rest of the restored version', async () => {
    const answer = held<SavedEnvironment>();
    vi.mocked(getEnvironmentHistory).mockResolvedValue({
      versions: [
        {
          ...config,
          changes: [],
          created_at: config.updated_at,
          revision: 0,
          setup_script: 'npm ci',
        },
      ],
    });
    vi.mocked(restoreEnvironment).mockReturnValueOnce(answer.promise);
    open({ ...config, variables: [plain('LATER', '1')] });
    fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.history' }));
    const restore = await screen.findByRole('button', { name: 'environment.restore' });
    restore.closest('details')!.open = true;
    fireEvent.click(restore);
    press('confirmRestore');
    expectBusy('confirmRestore');
    type('Renamed');
    await answer.answer({ ...config, revision: 2, setup_script: 'npm ci' });
    expect(name()).toHaveValue('Renamed');
    expect(await savedNext()).toMatchObject({
      revision: 2,
      name: 'Renamed',
      setup_script: 'npm ci',
      variables: [],
    });
  });

  it('marks a restore busy at its own version, not at another whose question opens meanwhile', async () => {
    vi.mocked(getEnvironmentHistory).mockResolvedValue({
      versions: [2, 1].map((revision) => ({
        ...config,
        changes: [],
        created_at: config.updated_at,
        revision,
      })),
    });
    vi.mocked(restoreEnvironment).mockReturnValueOnce(held<SavedEnvironment>().promise);
    open({ ...config, revision: 3 });
    fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.history' }));
    const [second, first] = await screen.findAllByRole('button', { name: 'environment.restore' });
    for (const version of [second, first]) version.closest('details')!.open = true;
    fireEvent.click(second);
    press('confirmRestore');
    expectBusy('confirmRestore');
    fireEvent.click(first);
    const other = screen.getByRole('button', { name: 'environment.confirmRestore' });
    expect(other).toHaveAttribute('aria-disabled', 'true');
    expect(other).toHaveAttribute('aria-busy', 'false');
  });
});

describe('a new environment without GitHub', () => {
  const connect = () => screen.getByRole('link', { name: 'temporaryWorkspace.connect' });
  const push = vi.fn();
  const onClose = vi.fn();
  const router = { push, prefetch: () => Promise.resolve() };
  // Outside the app a link finds its router in the one context, and `useRouter` in the other.
  const openNew = (props: { repos?: string[]; githubConnected?: boolean }) =>
    render(
      <RouterContext.Provider value={router as unknown as NextRouter}>
        <AppRouterContext.Provider value={router as unknown as AppRouterInstance}>
          <EnvironmentDialog
            initial={{ ...config, id: null, repo: '', name: '', revision: 0 }}
            globals={globals}
            onSaved={vi.fn()}
            onClose={onClose}
            {...props}
          />
        </AppRouterContext.Provider>
      </RouterContext.Provider>,
    );
  const type = () =>
    fireEvent.change(screen.getByPlaceholderText('environment.namePlaceholder'), {
      target: { value: 'Dev' },
    });
  const question = () => screen.queryByText('environment.discardConfirm');
  const answer = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
  const pagesOpened = () => push.mock.calls.map(([page]) => page);

  it('leads to where GitHub is connected, instead of an empty list', () => {
    openNew({ githubConnected: false });
    expect(connect()).toHaveAttribute('href', '/settings/integrations');
    expect(screen.queryByLabelText('environment.repository')).toBeNull();
  });

  it('goes straight there while nothing is typed', () => {
    openNew({ githubConnected: false });
    fireEvent.click(connect());
    expect(question()).toBeNull();
    expect(pagesOpened()).toEqual(['/settings/integrations']);
  });

  it('asks before the link drops what was typed, and goes there once it is discarded', () => {
    openNew({ githubConnected: false });
    type();
    fireEvent.click(connect());
    expect(question()).toBeInTheDocument();
    expect(push).not.toHaveBeenCalled();
    expect(onClose).not.toHaveBeenCalled();
    answer('environment.discard');
    expect(onClose).toHaveBeenCalledOnce();
    expect(pagesOpened()).toEqual(['/settings/integrations']);
  });

  it.each([
    ['Keep editing, then Escape', () => answer('environment.keepEditing')],
    ['Escape while it asks', () => {}],
  ])('only closes after %s', (_, first) => {
    openNew({ githubConnected: false });
    type();
    fireEvent.click(connect());
    first();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 'Escape' });
    expect(question()).toBeInTheDocument();
    answer('environment.discard');
    expect(onClose).toHaveBeenCalledOnce();
    expect(push).not.toHaveBeenCalled();
  });

  it.each(['ctrlKey', 'metaKey', 'shiftKey'])(
    'leaves a press with %s, which opens another tab or window, to the browser',
    (key) => {
      openNew({ githubConnected: false });
      type();
      let cancelled: boolean | undefined;
      const browser = (event: Event) => {
        cancelled = event.defaultPrevented;
        event.preventDefault();
      };
      window.addEventListener('click', browser);
      fireEvent.click(connect(), { [key]: true });
      window.removeEventListener('click', browser);
      expect(cancelled).toBe(false);
      expect(question()).toBeNull();
      expect(push).not.toHaveBeenCalled();
    },
  );

  it.each([
    ['GitHub is connected', { githubConnected: true }],
    ['the deployment lists repositories', { githubConnected: false, repos: ['org/web'] }],
  ])('offers the list where %s', (_, props) => {
    openNew(props);
    expect(screen.getByLabelText('environment.repository')).toBeInTheDocument();
    expect(screen.queryByRole('link')).toBeNull();
  });
});

it('lets go of a repository and a team that the newest lists no longer have', async () => {
  vi.mocked(saveEnvironment).mockResolvedValue({ ...config, id: 'created' });
  const form = (repos: string[], teams: (typeof platform)[]) => (
    <EnvironmentDialog
      initial={{ ...config, id: null, repo: '', name: '', revision: 0 }}
      globals={globals}
      repos={repos}
      teams={teams}
      onSaved={vi.fn()}
      onClose={vi.fn()}
    />
  );
  const { rerender } = render(form(['org/web', 'org/api'], [platform]));
  fireEvent.change(screen.getByPlaceholderText('environment.namePlaceholder'), {
    target: { value: 'Shared' },
  });
  const repository = () => screen.getByLabelText('environment.repository');
  chooseOption(repository(), 'org/api');
  chooseOption(screen.getByLabelText('environment.owner'), 'environment.ownerTeam');

  rerender(form(['org/web'], []));
  expect(repository()).toHaveTextContent('environment.chooseRepository');
  expect(screen.queryByText('environment.teamNew')).toBeNull();
  const save = screen.getByRole('button', { name: 'environment.save' });
  fireEvent.click(save);
  expect(await screen.findByRole('alert')).toHaveTextContent('environment.repositoryRequired');
  expect(saveEnvironment).not.toHaveBeenCalled();

  chooseOption(repository(), 'org/web');
  fireEvent.click(save);
  await waitFor(() => expect(saveEnvironment).toHaveBeenCalledOnce());
  expect(vi.mocked(saveEnvironment).mock.calls[0][0]).toMatchObject({
    name: 'Shared',
    repo: 'org/web',
    team: null,
  });
});
