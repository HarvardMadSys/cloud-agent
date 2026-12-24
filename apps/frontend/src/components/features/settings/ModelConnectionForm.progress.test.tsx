// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import * as edits from '@/lib/api/modelConnectionEdits';
import * as api from '@/lib/api/modelConnections';
import { APIError } from '@/lib/utils/errors';
import { held } from '@/test/heldRequest';
import { connectionList, modelConnection } from '@/test/modelConnections';
import { ModelConnectionForm } from './ModelConnectionForm';

vi.mock('@/lib/api/modelConnectionEdits', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnectionEdits')>()),
  createModelConnection: vi.fn(),
  updateModelConnection: vi.fn(),
}));

const connection = modelConnection({ id: `mconn_${'a'.repeat(32)}`, models: ['old-model'] });
const maxModels = connectionList([]).max_models;

/** Opens the form and holds its save: `tell` gives it progress, `save` settles it. */
function open(edited?: api.ModelConnection) {
  const save = held<api.ModelConnection>();
  let onChecks: ((checks: edits.ModelChecks) => void) | undefined;
  vi.mocked(edits.createModelConnection).mockImplementation((_, listener) => {
    onChecks = listener;
    return save.promise;
  });
  vi.mocked(edits.updateModelConnection).mockImplementation((_, __, listener) => {
    onChecks = listener;
    return save.promise;
  });
  const onSaved = vi.fn();
  render(
    <LocaleProvider>
      <ModelConnectionForm
        connection={edited}
        maxModels={maxModels}
        operate={(_, action) => action()}
        onSaved={onSaved}
        onCancel={vi.fn()}
        onUnsaid={vi.fn()}
      />
    </LocaleProvider>,
  );
  return {
    save,
    onSaved,
    tell: (checks: edits.ModelChecks) => act(async () => onChecks?.(checks)),
  };
}

function type(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } });
}

function addModel(model: string) {
  type('Model IDs', model);
  fireEvent.click(screen.getByRole('button', { name: 'Add' }));
}

function fillNew() {
  type('Connection name', 'Provider');
  type('Base URL', 'https://provider.example/v1');
  type('API key', 'private-key');
  addModel('model-a');
  // Left in the line: it is saved, and so checked, like the others.
  type('Model IDs', 'model-b');
}

/** The form's last status; the one before it is the suggestions'. */
const progressStatus = () => screen.getAllByRole('status').at(-1)!;

const submit = () => fireEvent.click(screen.getByRole('button', { name: 'Verify and save' }));

/** Each chip's model and what is said under it. */
function chips() {
  return within(screen.getAllByRole('list')[0])
    .getAllByRole('listitem')
    .map((chip) => chip.textContent);
}

beforeEach(async () => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  await loadDictionary('zh-CN');
});
afterEach(cleanup);

it('names each model with its state while a new connection is verified, and counts them', async () => {
  const { save, onSaved, tell } = open();
  fillNew();
  submit();

  const status = progressStatus();
  expect(status).toHaveTextContent('this can take up to four minutes.');
  expect(status).toHaveTextContent('0 of 2 checked');
  expect(chips()).toEqual(['model-aWaiting', 'model-bWaiting']);

  await tell({ 'model-a': 'checked', 'model-b': 'checking' });
  expect(chips()).toEqual(['model-aChecked', 'model-bChecking']);
  expect(status).toHaveTextContent('1 of 2 checked');

  const saved = modelConnection({ id: 'mconn_new' });
  await save.answer(saved);
  expect(onSaved).toHaveBeenCalledExactlyOnceWith(saved);
});

it('says a new count politely and by itself', async () => {
  const { tell } = open();
  fillNew();
  submit();
  const status = progressStatus();
  expect(status).toHaveAttribute('aria-live', 'polite');
  expect(status).toHaveAttribute('aria-atomic', 'false');
  const sentence = within(status).getByText(/four minutes/);
  const count = within(status).getByText('0 of 2 checked');
  await tell({ 'model-a': 'checked', 'model-b': 'checking' });
  expect(sentence).toBeInTheDocument();
  expect(count).toHaveTextContent(/^1 of 2 checked$/);
});

it('shows a state only on the models an edit checks', async () => {
  open(connection);
  type('Model IDs', 'new-model');
  submit();
  expect(chips()).toEqual(['old-model', 'new-modelWaiting']);
  expect(progressStatus()).toHaveTextContent('0 of 1 checked');
});

it('shows no progress for a save that checks nothing', () => {
  open(connection);
  type('Connection name', 'Renamed');
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  expect(edits.updateModelConnection).toHaveBeenCalledTimes(1);
  expect(chips()).toEqual(['old-model']);
  expect(progressStatus()).toBeEmptyDOMElement();
});

it('takes the progress away after a failure, and keeps every input', async () => {
  const { save, tell } = open();
  fillNew();
  submit();
  await tell({ 'model-a': 'checked', 'model-b': 'checking' });
  await save.refuse(new APIError(api.VERIFICATION_TIMEOUT, 'Too long.', 504));

  expect(chips()).toEqual(['model-a', 'model-b']);
  expect(progressStatus()).toBeEmptyDOMElement();
  expect(screen.getByRole('alert')).toBeInTheDocument();
  expect(screen.getByLabelText('API key')).toHaveValue('private-key');
});

it('says the states in Chinese', async () => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  const { tell } = open(connection);
  type('模型 ID', 'new-model');
  fireEvent.click(screen.getByRole('button', { name: '验证并保存' }));
  expect(chips()).toEqual(['old-model', 'new-model等待中']);
  await tell({ 'new-model': 'checking' });
  expect(chips()).toEqual(['old-model', 'new-model检查中']);
  await tell({ 'new-model': 'checked' });
  expect(chips()).toEqual(['old-model', 'new-model已检查']);
  expect(progressStatus()).toHaveTextContent('已检查 1/1 个');
});
