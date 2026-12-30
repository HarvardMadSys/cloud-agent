// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { listModelConnections } from '@/lib/api/modelConnections';
import { createModelAccount, type SetupProgress } from '@/lib/api/modelSetup';
import { APIError } from '@/lib/utils/errors';
import { held } from '@/test/heldRequest';
import { connectionList, modelConnection } from '@/test/modelConnections';
import { onModelConnectionsChanged } from '@/lib/api/modelConnectionEvents';
import { setModelSetup, useModelSetup } from './modelSetup';
import { ModelSetupProgress } from './ModelSetupProgress';
import { setUpModels } from './runModelSetup';

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
}));
vi.mock('@/lib/api/modelSetup', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelSetup')>()),
  createModelAccount: vi.fn(),
}));

const URL = 'https://inference.example/v1';
const changed = vi.fn();
let unlisten = () => {};

beforeEach(() => {
  vi.useFakeTimers();
  changed.mockReset();
  unlisten = onModelConnectionsChanged(changed);
});

afterEach(() => {
  unlisten();
  cleanup();
  setModelSetup({});
  vi.useRealTimers();
});

function Shown() {
  const { setup, failure } = useModelSetup();
  if (setup) return <ModelSetupProgress setup={setup} />;
  return <p>{failure ? 'failed' : 'nothing'}</p>;
}

function start() {
  const answer = held<Awaited<ReturnType<typeof createModelAccount>>>();
  let tell!: (progress: SetupProgress) => void;
  vi.mocked(createModelAccount).mockImplementation((onProgress) => {
    tell = onProgress;
    return answer.promise;
  });
  render(<Shown />);
  let ended!: Promise<void>;
  act(() => {
    ended = setUpModels(URL, false);
    ended.catch(() => undefined);
  });
  return { answer, ended, tell: (progress: SetupProgress) => act(() => tell(progress)) };
}

const models = (...states: ('waiting' | 'checking' | 'checked')[]) =>
  states.map((state, index) => ({ model: `m${index + 1}`, state }));
const wait = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const bar = () => screen.getByRole('progressbar');

it('says each step, says when the first model is ready, and goes once it is done', async () => {
  const { answer, tell } = start();
  expect(screen.getByRole('status')).toHaveTextContent('Setting up your models');
  expect(bar()).toHaveAttribute('aria-valuetext', 'Creating your account');

  tell({ stage: 'models', models: models('checking', 'checking', 'waiting'), saved: [] });
  expect(bar()).toHaveAttribute('aria-valuetext', 'Checking m1');
  expect(changed).not.toHaveBeenCalled();

  tell({ stage: 'models', models: models('checked', 'checking', 'checking'), saved: ['m1'] });
  expect(screen.getByRole('status')).toHaveTextContent('Your first model is ready');
  expect(bar()).toHaveAttribute('aria-valuetext', 'Checking m2');
  expect(bar()).toHaveAttribute('aria-valuenow', '2');
  expect(bar()).toHaveAttribute('aria-valuemax', '4');
  // The composer reads the models again for each that is saved, not for each that is checked.
  expect(changed).toHaveBeenCalledTimes(1);
  tell({ stage: 'models', models: models('checked', 'checked', 'checking'), saved: ['m1'] });
  expect(changed).toHaveBeenCalledTimes(1);

  tell({ stage: 'models', models: models('checked', 'checked', 'checked'), saved: ['m1', 'm3'] });
  await answer.answer({ connection: modelConnection(), skipped_models: ['m2'] });
  expect(screen.getByRole('status')).toHaveTextContent('Your models are ready');
  expect(bar()).toHaveAttribute('aria-valuetext', '2 models added');
  await wait(2000);
  expect(screen.getByText('nothing')).toBeInTheDocument();
});

it('fails when the answer is lost before anything is saved', async () => {
  const { answer, ended } = start();
  await answer.refuse(new APIError('NETWORK_ERROR', 'The answer ended early.'));
  await expect(ended).rejects.toThrow();
  expect(screen.getByText('failed')).toBeInTheDocument();
});

const lists = (...saved: string[]) =>
  vi
    .mocked(listModelConnections)
    .mockResolvedValue(
      connectionList(saved.length ? [modelConnection({ base_url: URL, models: saved })] : []),
    );

it('follows a setup whose answer is lost after a model was saved, to its end', async () => {
  lists('m1');
  const { answer, ended, tell } = start();
  tell({ stage: 'models', models: models('checked', 'checking', 'waiting'), saved: ['m1'] });
  await answer.refuse(new APIError('NETWORK_ERROR', 'The answer ended early.'));
  await wait(3000);
  expect(screen.getByRole('status')).toHaveTextContent('Your first model is ready');
  expect(changed).toHaveBeenCalledTimes(1);

  lists('m1', 'm2');
  await wait(3000);
  expect(changed).toHaveBeenCalledTimes(2);
  expect(bar()).toHaveAttribute('aria-valuetext', 'Checking your models');

  lists('m1', 'm2', 'm3');
  await wait(3000);
  await ended;
  expect(screen.getByRole('status')).toHaveTextContent('Your models are ready');
  expect(bar()).toHaveAttribute('aria-valuetext', '3 models added');
});

it('says nothing more of a connection that the owner deleted meanwhile', async () => {
  lists();
  const { answer, ended, tell } = start();
  tell({ stage: 'models', models: models('checked', 'checking'), saved: ['m1'] });
  await answer.refuse(new APIError('model_sign_in_connection_deleted', 'It was deleted.', 409));
  await ended;
  expect(screen.getByText('nothing')).toBeInTheDocument();
});

it('waits for a setup that already runs instead of refusing, until no more models come', async () => {
  lists();
  const { answer, ended } = start();
  await answer.refuse(new APIError('model_sign_in_in_progress', 'Already being set up.', 409));
  expect(bar()).toHaveAttribute('aria-valuetext', 'Checking your models');
  await wait(3000);
  lists('m1');
  await wait(3000);
  expect(screen.getByRole('status')).toHaveTextContent('Your first model is ready');
  await wait(60_000);
  lists('m1', 'm2');
  await wait(60_000);
  expect(screen.getByRole('status')).toHaveTextContent('Your first model is ready');
  await wait(20_000);
  await ended;
  expect(changed).toHaveBeenCalledTimes(3);
});

it('gives up on a setup that never saves anything', async () => {
  lists();
  const { answer, ended } = start();
  await answer.refuse(new APIError('model_sign_in_in_progress', 'Already being set up.', 409));
  await wait(125_000);
  await expect(ended).rejects.toThrow('Already being set up.');
  expect(screen.getByText('failed')).toBeInTheDocument();
});

it('shows nothing of it to another account', async () => {
  const { tell } = start();
  act(() => clearAccountResources());
  tell({ stage: 'models', models: models('checked'), saved: ['m1'] });
  expect(changed).not.toHaveBeenCalled();
  cleanup();
  render(<Shown />);
  expect(screen.getByText('nothing')).toBeInTheDocument();
});
