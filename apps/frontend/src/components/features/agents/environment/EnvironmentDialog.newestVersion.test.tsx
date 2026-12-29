// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  getEnvironmentHistory,
  restoreEnvironment,
  saveEnvironment,
  saveGlobalVariables,
  testEnvironment,
} from '@/lib/api/environments';
import type { EnvironmentConfig, EnvironmentVersion } from '@/lib/api/environments';
import { ENGLISH } from '@/lib/i18n/english';
import '@/lib/i18n/dictionaries/environmentEditor';
import type { TranslationKey, TranslationVars } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { globalEnvironment, savedEnvironment, savedVariable } from '@/test/environments';
import { EnvironmentDialog } from './EnvironmentDialog';

const t = (key: TranslationKey, vars: TranslationVars = {}) =>
  ENGLISH[key].replace(/\{(\w+)\}/g, (_, name: string) => String(vars[name]));
vi.mock('@/components/providers', () => ({ useT: () => t, useLocale: () => ({ locale: 'en' }) }));
vi.mock('@/lib/api/environments', () => ({
  getEnvironmentHistory: vi.fn(),
  getEnvironmentRun: vi.fn(),
  getGlobalEnvironment: vi.fn(async () => globalEnvironment()),
  restoreEnvironment: vi.fn(),
  saveEnvironment: vi.fn(),
  saveGlobalVariables: vi.fn(),
  testEnvironment: vi.fn(),
}));

const token = savedVariable({ name: 'TOKEN', secret: true, value: null });
const opened = savedEnvironment({ name: 'Dev', variables: [token], setup_script: 'npm ci' });

/** What the service holds: a save that names another version is refused, as there. */
let versions: EnvironmentVersion[];
const version = (
  base: EnvironmentConfig,
  changes: Partial<EnvironmentVersion> = {},
): EnvironmentVersion =>
  ({
    ...base,
    id: base.id ?? 'global',
    changes: [],
    created_at: '2026-01-01',
    ...changes,
  }) as never;
const conflict = () =>
  new APIError('UNKNOWN_ERROR', 'Environment changed; refresh before saving', 409);

beforeEach(() => {
  vi.mocked(getEnvironmentHistory).mockImplementation(async () => ({ versions }));
  const save = async (changes: Partial<EnvironmentConfig>, revision: number) => {
    if (revision !== versions[0].revision) throw conflict();
    versions = [version({ ...versions[0], ...changes }, { revision: revision + 1 }), ...versions];
    return versions[0];
  };
  vi.mocked(saveEnvironment).mockImplementation(({ variables: _, ...value }) =>
    save(value, value.revision),
  );
  vi.mocked(saveGlobalVariables).mockImplementation((revision) => save({}, revision));
  vi.mocked(restoreEnvironment).mockImplementation((_, revision) => save({}, revision));
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function open(initial: EnvironmentConfig = opened) {
  render(
    <EnvironmentDialog
      initial={initial}
      globals={globalEnvironment()}
      onSaved={vi.fn()}
      onClose={vi.fn()}
    />,
  );
}
function savedElsewhere(changes: Partial<EnvironmentVersion>, from: EnvironmentConfig = opened) {
  versions = [version({ ...from, revision: from.revision + 1 }, changes), version(from)];
}
const tab = (name: string) => fireEvent.click(screen.getByRole('tab', { name }));
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));
const name = () => screen.getByRole('textbox', { name: 'Name' });
function typeScript(text: string) {
  tab('Scripts');
  fireEvent.change(screen.getByLabelText('Install script'), { target: { value: text } });
}

it('moves the form to the version saved elsewhere, and saves only once asked again', async () => {
  savedElsewhere({
    name: 'Renamed',
    setup_script: 'yarn',
    changes: [{ name: 'TOKEN', operation: 'replace', secret: true, phase: 'both' }],
  });
  open();
  typeScript('pnpm i');
  press('Save and test');
  const alert = await screen.findByRole('alert');
  expect(alert.textContent?.split('\n')).toEqual([
    'A newer version was saved. You now see version 2, and your changes are kept. Check it, then try again.',
    'Also changed there: Install script. Saving keeps yours.',
    'Secrets replaced there: TOKEN.',
  ]);
  expect(name()).toHaveValue('Renamed');
  expect(screen.getByLabelText('Install script')).toHaveValue('pnpm i');
  expect(saveEnvironment).toHaveBeenCalledOnce();
  expect(testEnvironment).not.toHaveBeenCalled();

  press('Save');
  expect(await screen.findByText('Saved. New tasks use this version.')).toBeInTheDocument();
  expect(vi.mocked(saveEnvironment).mock.calls[1][0]).toMatchObject({
    revision: 2,
    name: 'Renamed',
    setup_script: 'pnpm i',
  });
  expect(screen.queryByRole('alert')).toBeNull();
});

it('moves the personal global variables too', async () => {
  const globals = globalEnvironment({ id: 'global', revision: 3 });
  const region = savedVariable({ name: 'REGION', value: 'east' });
  savedElsewhere({ variables: [region] }, globals);
  open(globals);
  press('Add variable');
  fireEvent.change(screen.getByLabelText('Variable name'), { target: { value: 'STAGE' } });
  press('Save');
  expect(await screen.findByRole('alert')).toHaveTextContent('You now see version 4');
  expect(screen.getByText('REGION')).toBeInTheDocument();
  press('Save');
  await waitFor(() => expect(saveGlobalVariables).toHaveBeenCalledTimes(2));
  const [revision, rows] = vi.mocked(saveGlobalVariables).mock.calls[1];
  expect([revision, rows.map((row) => row.name).sort()]).toEqual([4, ['REGION', 'STAGE']]);
});

it('keeps the text on screen when the environment is gone', async () => {
  vi.mocked(saveEnvironment).mockRejectedValue(new APIError('UNKNOWN_ERROR', 'Not found', 404));
  open();
  typeScript('pnpm i');
  press('Save');
  expect(await screen.findByRole('alert')).toHaveTextContent('no longer available');
  expect(screen.getByLabelText('Install script')).toHaveValue('pnpm i');
});

it.each([
  [404, 'no longer available'],
  [503, 'Try again later'],
])('keeps the form when the newest version cannot be read: %s', async (status, said) => {
  savedElsewhere({ setup_script: 'yarn' });
  vi.mocked(getEnvironmentHistory).mockRejectedValueOnce(
    new APIError('UNKNOWN_ERROR', 'Try again later', status),
  );
  open();
  typeScript('pnpm i');
  press('Save');
  expect(await screen.findByRole('alert')).toHaveTextContent(said);
  expect(screen.getByLabelText('Install script')).toHaveValue('pnpm i');
  // It still names the version it came from, so the next Save is no overwrite either.
  press('Save');
  expect(await screen.findByText(/Also changed there: Install script/)).toBeInTheDocument();
  expect(vi.mocked(saveEnvironment).mock.calls.map(([sent]) => sent.revision)).toEqual([1, 1]);
});

it('moves an unchanged form to the newest version when its test is refused', async () => {
  savedElsewhere({ setup_script: 'yarn' });
  vi.mocked(testEnvironment).mockImplementation(async (_, revision) => {
    if (revision !== versions[0].revision) {
      throw new APIError('environment_changed', 'Environment version changed', 409);
    }
    return { id: 'run', state: 'queued', steps: [] } as never;
  });
  open();
  press('Test');
  expect(await screen.findByRole('alert')).toHaveTextContent('You now see version 2');
  expect(testEnvironment).toHaveBeenCalledOnce();
  press('Test');
  await waitFor(() => expect(testEnvironment).toHaveBeenLastCalledWith('env', 2, 0));
  await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
  expect(saveEnvironment).not.toHaveBeenCalled();
  tab('Scripts');
  expect(screen.getByLabelText('Install script')).toHaveValue('yarn');
});

const restored = { operation: 'restore', source_revision: 1 };
it.each([
  ['a version was restored since', () => savedElsewhere({ changes: [restored] as never })],
  ['the history does not reach back', () => void (versions = [version(opened, { revision: 60 })])],
])('says that a Secret typed here may have changed when %s', async (_, happened) => {
  happened();
  open();
  fireEvent.change(screen.getByLabelText('Value TOKEN'), { target: { value: 'typed-secret' } });
  press('Save');
  expect(await screen.findByRole('alert')).toHaveTextContent(
    'May have changed there too: TOKEN. Saving keeps yours.',
  );
  expect(screen.getByLabelText('Value TOKEN')).toHaveValue('typed-secret');
});

it('says nothing of another place when its own save had lost its answer', async () => {
  versions = [version({ ...opened, revision: 2, setup_script: 'pnpm i' }), version(opened)];
  open();
  typeScript('pnpm i --prod');
  press('Save');
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('Also changed there: Install script. Saving keeps yours.');
  expect(alert).not.toHaveTextContent(/elsewhere|both places/);
});

it('says why a name was refused while the version is still the newest', async () => {
  versions = [version(opened)];
  vi.mocked(saveEnvironment).mockRejectedValue(
    new APIError('UNKNOWN_ERROR', 'An environment already uses this name', 409),
  );
  open();
  fireEvent.change(name(), { target: { value: 'Taken' } });
  press('Save');
  expect(await screen.findByRole('alert')).toHaveTextContent('already uses this name');
  expect(name()).toHaveValue('Taken');
});

it('restores a version over the newest one only once asked again', async () => {
  versions = [version({ ...opened, revision: 2 }), version(opened)];
  open({ ...opened, revision: 2 });
  tab('History');
  fireEvent.click(await screen.findByText('Version 1'));
  press('Restore');
  versions = [version({ ...opened, revision: 3 }), ...versions];
  press('Restore this version');
  expect(await screen.findByRole('alert')).toHaveTextContent('You now see version 3');
  expect(restoreEnvironment).toHaveBeenCalledOnce();
  press('Restore this version');
  await waitFor(() => expect(restoreEnvironment).toHaveBeenLastCalledWith('env', 3, 1, false));
});
