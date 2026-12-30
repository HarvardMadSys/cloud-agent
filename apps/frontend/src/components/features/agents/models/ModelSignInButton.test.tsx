// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelConnectionList, ModelSignInOffer } from '@/lib/api/modelConnections';
import type { SetupProgress } from '@/lib/api/modelSetup';

import { ModelSignInCard } from './ModelSignInButton';
import { setModelSetup } from './modelSetup';
import { press } from '@/test/heldRequest';
// Loaded on first use: here before the first test, so that no wait includes it.
import './ModelSetupProgress';
import './runModelSetup';

const api = vi.hoisted(() => ({ start: vi.fn(), create: vi.fn() }));

vi.mock('@/lib/api/modelConnections', () => ({
  startModelSignIn: api.start,
}));
vi.mock('@/lib/api/modelSetup', () => ({
  createModelAccount: api.create,
  SETUP_RUNNING: 'running',
}));
vi.mock('@/components/features/agents/githubAccess', () => ({ leaveFor: vi.fn() }));

beforeEach(() => {
  api.start.mockReset();
  api.create.mockReset();
});

afterEach(() => {
  cleanup();
  setModelSetup({});
});

function list(offer: ModelSignInOffer | null): ModelConnectionList {
  return { configured: true, enabled: true, sign_in: offer } as unknown as ModelConnectionList;
}

const oneClick: ModelSignInOffer = {
  name: 'Example Inference',
  base_url: 'https://inference.example/v1',
  creates_account: true,
};

describe('ModelSignInCard', () => {
  it('offers one click, without naming the provider, where it makes the account', async () => {
    api.create.mockResolvedValue({ connection: { models: [] }, skipped_models: [] });
    const { container } = render(<ModelSignInCard list={list(oneClick)} editing={false} />);
    expect(container).toHaveTextContent('Add verified models to your connections');
    expect(container).not.toHaveTextContent('Example Inference');

    fireEvent.click(screen.getByRole('button', { name: 'Set up models' }));

    expect(await screen.findByText('Your models are ready')).toBeInTheDocument();
    expect(api.create).toHaveBeenCalledTimes(1);
    expect(api.start).not.toHaveBeenCalled();
  });

  it('reads the list again after a failure too, which may have saved', async () => {
    api.create.mockRejectedValue(new Error('Verifying your models took too long.'));
    const changed = vi.fn();
    window.addEventListener('agents.model-connections.changed', changed);
    render(<ModelSignInCard list={list(oneClick)} editing={false} />);

    fireEvent.click(screen.getByRole('button', { name: 'Set up models' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Verifying your models took too long.',
    );
    expect(changed).toHaveBeenCalledTimes(1);
    window.removeEventListener('agents.model-connections.changed', changed);
  });

  it('keeps the trip where the provider does not make the account', () => {
    const { container } = render(
      <ModelSignInCard
        list={list({
          name: 'Example Inference',
          base_url: 'https://inference.example/v1',
          creates_account: false,
        })}
        editing={false}
      />,
    );
    expect(container).toHaveTextContent('Example Inference');
    expect(
      screen.getByRole('button', { name: 'Create or link an account at Example Inference' }),
    ).toBeInTheDocument();
  });

  it('offers nothing while a connection is being edited', () => {
    const { container } = render(<ModelSignInCard list={list(oneClick)} editing />);
    expect(container).toBeEmptyDOMElement();
  });

  it('says how far the setup is where the button was, and gives it back after a failure', async () => {
    let tell!: (progress: SetupProgress) => void;
    let fail!: (cause: Error) => void;
    api.create.mockImplementation((onProgress: typeof tell) => {
      tell = onProgress;
      return new Promise((_resolve, reject) => {
        fail = reject;
      });
    });
    render(<ModelSignInCard list={list(oneClick)} editing={false} />);
    press(screen.getByRole('button', { name: 'Set up models' }));

    const setup = await screen.findByRole('group', { name: 'Setting up your models' });
    expect(setup).toHaveFocus();
    expect(setup).toHaveTextContent('Creating your account');
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
    act(() =>
      tell({
        stage: 'models',
        models: [
          { model: 'model-a', state: 'checking' },
          { model: 'model-b', state: 'waiting' },
        ],
        saved: [],
      }),
    );
    expect(await screen.findByText('Checking model-a')).toBeInTheDocument();
    expect(setup).toHaveTextContent('0 of 2');

    await act(async () => fail(new Error('Verifying your models took too long.')));
    expect(await screen.findByRole('alert')).toHaveTextContent('Verifying your models');
    const button = screen.getByRole('button', { name: 'Set up models' });
    expect(button).toHaveFocus();
    expect(button).toHaveAttribute('aria-disabled', 'false');
    expect(api.create).toHaveBeenCalledTimes(1);

    // Said once: the next visit starts afresh.
    cleanup();
    render(<ModelSignInCard list={list(oneClick)} editing={false} />);
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Set up models' })).not.toHaveFocus();
  });
});
