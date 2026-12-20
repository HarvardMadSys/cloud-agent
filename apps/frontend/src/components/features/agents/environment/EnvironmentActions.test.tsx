// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { EnvironmentDialog } from './EnvironmentDialog';
import { actionProblem } from './EnvironmentActions';
import { saveEnvironment } from '@/lib/api/environments';
import type {
  EnvironmentAction,
  EnvironmentConfig,
  SavedEnvironment,
} from '@/lib/api/environments';

// Keys stand for the words, followed by the values put in them.
vi.mock('@/components/providers', () => ({
  useT: () => (key: string, vars?: Record<string, unknown>) =>
    vars ? `${key} ${Object.values(vars).join(' ')}` : key,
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

const tests: EnvironmentAction = { id: 'tests', name: 'Tests', command: 'npm test', cwd: '.' };
const config: SavedEnvironment = {
  id: 'env',
  repo: 'org/repo',
  name: 'Dev',
  revision: 1,
  variables: [],
  setup_script: '',
  start_script: '',
  verify_script: '',
  actions: [tests],
};
const globals: EnvironmentConfig = { ...config, id: null, repo: null, name: 'Global', actions: [] };

function open(initial = config) {
  render(
    <EnvironmentDialog initial={initial} globals={globals} onSaved={vi.fn()} onClose={vi.fn()} />,
  );
  fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.actions' }));
}

const save = () => fireEvent.click(screen.getByRole('button', { name: 'environment.save' }));
const second = (label: string) => screen.getAllByLabelText(label)[1];

describe('an action the service would refuse', () => {
  it('is named in words, on the Actions tab, and never sent', async () => {
    open();
    fireEvent.click(screen.getByRole('button', { name: 'environment.addAction' }));
    // Saved from another tab, the dialog goes back to the action to fix.
    fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.variables' }));
    save();
    expect(await screen.findByRole('alert')).toHaveTextContent('environment.actionNameRequired 2');
    expect(screen.getByRole('tab', { name: 'environment.tab.actions' })).toHaveAttribute(
      'aria-selected',
      'true',
    );

    fireEvent.change(second('environment.actionName'), { target: { value: 'Serve' } });
    save();
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('environment.actionCommandRequired 2'),
    );

    fireEvent.change(second('environment.command'), { target: { value: 'npm run dev' } });
    fireEvent.change(second('environment.directory'), { target: { value: '../other' } });
    save();
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('environment.actionDirectoryInvalid 2'),
    );
    expect(saveEnvironment).not.toHaveBeenCalled();
  });

  it("is one with an earlier one's name, though an environment saved with both opens", async () => {
    vi.mocked(saveEnvironment).mockImplementation(async (value) => ({
      ...config,
      ...value,
      id: config.id,
      revision: 2,
      variables: [],
    }));
    // Saved before names had to differ: it opens with both, and saving asks for a new name.
    open({ ...config, actions: [tests, { ...tests, id: 'again', name: ' TESTS ' }] });
    expect(screen.getAllByLabelText('environment.actionName')).toHaveLength(2);
    fireEvent.click(screen.getByRole('tab', { name: 'environment.tab.variables' }));
    fireEvent.change(screen.getByPlaceholderText('environment.namePlaceholder'), {
      target: { value: 'Renamed' },
    });
    save();
    expect(await screen.findByRole('alert')).toHaveTextContent('environment.actionNameTaken 2 1');
    expect(screen.getByRole('tab', { name: 'environment.tab.actions' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(saveEnvironment).not.toHaveBeenCalled();

    fireEvent.change(second('environment.actionName'), { target: { value: 'Tests again' } });
    save();
    await waitFor(() => expect(saveEnvironment).toHaveBeenCalledOnce());
  });

  it('is sent once every action is whole', async () => {
    vi.mocked(saveEnvironment).mockImplementation(async (value) => ({
      ...config,
      ...value,
      id: config.id,
      revision: 2,
      variables: [],
    }));
    open();
    fireEvent.click(screen.getByRole('button', { name: 'environment.addAction' }));
    fireEvent.change(second('environment.actionName'), { target: { value: 'Serve' } });
    fireEvent.change(second('environment.command'), { target: { value: 'npm run dev' } });
    fireEvent.change(second('environment.directory'), { target: { value: 'apps/web' } });
    save();
    await waitFor(() => expect(saveEnvironment).toHaveBeenCalledOnce());
    expect(vi.mocked(saveEnvironment).mock.lastCall![0].actions).toEqual([
      tests,
      expect.objectContaining({ name: 'Serve', command: 'npm run dev', cwd: 'apps/web' }),
    ]);
  });
});

it('holds each field to the length the service accepts, and the list to 20', () => {
  const actions = Array.from({ length: 19 }, (_, index) => ({ ...tests, id: `a${index}` }));
  open({ ...config, actions });
  expect(screen.getAllByLabelText('environment.actionName')[0]).toHaveAttribute('maxLength', '80');
  expect(screen.getAllByLabelText('environment.command')[0]).toHaveAttribute('maxLength', '8000');
  const add = screen.getByRole('button', { name: 'environment.addAction' });
  expect(add).toBeEnabled();
  fireEvent.click(add);
  expect(screen.getAllByLabelText('environment.actionName')).toHaveLength(20);
  expect(add).toBeDisabled();
  expect(screen.getByText('environment.actionLimit 20')).toBeInTheDocument();
});

it('refuses a working directory outside the workspace, as the service does', () => {
  const problem = (cwd: string) => actionProblem([{ ...tests, cwd }])?.key ?? null;
  for (const cwd of ['/etc', '..', 'apps/../..', 'a/..', 'a\0b']) {
    expect(problem(cwd)).toBe('environment.actionDirectoryInvalid');
  }
  // The service reads an empty directory as the workspace itself.
  for (const cwd of ['.', '', 'apps/web', './apps', 'a..b']) {
    expect(problem(cwd)).toBeNull();
  }
  expect(actionProblem([tests, { ...tests, id: 'b', name: ' ' }])).toEqual({
    key: 'environment.actionNameRequired',
    vars: { number: 2 },
  });
});

it('compares action names as the service does: trimmed, and in any case', () => {
  const named = (...names: string[]) =>
    actionProblem(names.map((name, index) => ({ ...tests, id: `a${index}`, name })));
  expect(named('Tests', 'Serve', ' tests ')).toEqual({
    key: 'environment.actionNameTaken',
    vars: { number: 3, first: 1 },
  });
  expect(named('Serve', 'SERVE')?.key).toBe('environment.actionNameTaken');
  expect(named('Tests', 'Tests 2', 'Test')).toBeNull();
});
