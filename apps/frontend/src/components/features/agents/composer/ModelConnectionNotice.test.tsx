// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AgentConfigApi } from '@/lib/api/agents';
import { agentConfig, providedSource } from '@/test/connectionConfig';

import { leaveFor } from '../githubAccess';
import { takeReturnPath } from '../githubReturn';
import { ModelConnectionNotice } from './ModelConnectionNotice';

const signIn = vi.hoisted(() => ({ start: vi.fn(), create: vi.fn() }));
const startModelSignIn = signIn.start;
const createModelAccount = signIn.create;

vi.mock('@/lib/api/modelConnections', () => ({
  startModelSignIn: signIn.start,
  createModelAccount: signIn.create,
}));
vi.mock('../githubAccess', () => ({ leaveFor: vi.fn() }));

beforeEach(() => {
  sessionStorage.clear();
  startModelSignIn.mockReset();
  createModelAccount.mockReset();
  (leaveFor as unknown as ReturnType<typeof vi.fn>).mockReset();
});

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['codex'],
    github_connected: true,
    github_install_url: null,
    model_connections_enabled: true,
    model_connections: [],
    ...overrides,
  });
}

afterEach(cleanup);

describe('ModelConnectionNotice', () => {
  it('asks an owner with nothing to run on to set up a connection', () => {
    render(<ModelConnectionNotice config={config({ model_connection_required: true })} />);
    expect(screen.getByRole('status')).toHaveTextContent('Connect your model to start a task');
    expect(screen.getByRole('link', { name: 'Set up a model connection' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );
  });

  it('says nothing to an owner the deployment provides a model to', () => {
    const provided = [providedSource(['house-fast'])];
    const { container, rerender } = render(
      <ModelConnectionNotice
        config={config({ model_connection_required: false, provided_sources: provided })}
      />,
    );
    expect(container).toBeEmptyDOMElement();
    // A provided model that can run is enough, whatever else an answer says.
    rerender(
      <ModelConnectionNotice
        config={config({ model_connection_required: true, provided_sources: provided })}
      />,
    );
    expect(container).toBeEmptyDOMElement();
  });

  it('names the provided connection, never a provider, when it offers this owner nothing', () => {
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          provided_sources: [providedSource([], { name: 'House models' })],
        })}
      />,
    );
    const notice = screen.getByRole('status');
    expect(notice).toHaveTextContent(
      'House models, which this deployment provides, has no model this account can use right now.',
    );
    expect(notice).toHaveTextContent('add a connection of your own');
    expect(screen.getByRole('link', { name: 'Set up a model connection' })).toBeInTheDocument();
  });

  it('offers no setup where the deployment has switched model connections off', () => {
    render(
      <ModelConnectionNotice
        config={config({ model_connection_required: true, model_connections_enabled: false })}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent('Model connections are unavailable');
    expect(screen.queryByRole('link')).not.toBeInTheDocument();
  });

  it('asks an owner whose connection could run but is disabled to enable it', () => {
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          disabled_model_connections: 1,
          model_sign_in: { name: 'Example Inference', base_url: 'https://api.provider.example/v1' },
        })}
      />,
    );
    const notice = screen.getByRole('status');
    expect(notice).toHaveTextContent('Enable a model connection to start a task');
    expect(notice).not.toHaveTextContent('Connect your model');
    expect(screen.getByRole('link', { name: 'Open model connections' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );
    // They have a connection already: no offer to get a key for a new one.
    expect(screen.queryByRole('button', { name: /Sign in/ })).not.toBeInTheDocument();
  });

  it('says nothing before the configuration has loaded', () => {
    const { container } = render(<ModelConnectionNotice config={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it('offers signing in at the provider first, and setting one up by hand beside it', async () => {
    window.history.replaceState(null, '', '/?repo=acme%2Fapp');
    startModelSignIn.mockResolvedValue('https://provider.example/authorize/key?code_challenge=x');
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          model_sign_in: { name: 'Example Inference', base_url: 'https://api.provider.example/v1' },
        })}
      />,
    );
    expect(screen.getByRole('status')).toHaveTextContent(
      'Create a Example Inference account, or link the one you have',
    );
    expect(screen.getByRole('link', { name: 'Add a connection by hand' })).toHaveAttribute(
      'href',
      '/settings/models#settings-connections',
    );

    fireEvent.click(
      screen.getByRole('button', { name: 'Create or link a Example Inference account' }),
    );

    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith(
        'https://provider.example/authorize/key?code_challenge=x',
      ),
    );
    // The callback page comes back here.
    expect(takeReturnPath()).toBe('/?repo=acme%2Fapp');
  });

  it('moves to the address the sign-in comes back to before leaving from another', async () => {
    window.history.replaceState(null, '', '/?repo=acme%2Fapp');
    const callback = encodeURIComponent('https://app.example/settings/models/connected?state=s');
    startModelSignIn.mockResolvedValue(
      `https://provider.example/authorize/key?callback_url=${callback}`,
    );
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          model_sign_in: { name: 'Example Inference', base_url: 'https://api.provider.example/v1' },
        })}
      />,
    );
    fireEvent.click(
      screen.getByRole('button', { name: 'Create or link a Example Inference account' }),
    );
    await waitFor(() =>
      expect(leaveFor).toHaveBeenCalledWith('https://app.example/?repo=acme%2Fapp'),
    );
    // Nothing is noted at this address: the trip starts again at the other.
    expect(takeReturnPath()).toBeNull();
  });

  it('says why signing in could not start, and stays', async () => {
    startModelSignIn.mockRejectedValue(new Error('This deployment does not offer it.'));
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          model_sign_in: { name: 'Example Inference', base_url: 'https://api.provider.example/v1' },
        })}
      />,
    );

    fireEvent.click(
      screen.getByRole('button', { name: 'Create or link a Example Inference account' }),
    );

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'This deployment does not offer it.',
    );
    expect(leaveFor).not.toHaveBeenCalled();
  });

  it('sets models up in one click where the provider makes the account, and stays', async () => {
    createModelAccount.mockResolvedValue({ connection: {}, skipped_models: [] });
    const changed = vi.fn();
    window.addEventListener('agents.model-connections.changed', changed);
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          model_sign_in: {
            name: 'Example Inference',
            base_url: 'https://api.provider.example/v1',
            creates_account: true,
          },
        })}
      />,
    );
    const notice = screen.getByRole('status');
    expect(notice).toHaveTextContent('Set up models in one click to run tasks.');
    expect(notice).not.toHaveTextContent('Example Inference');

    fireEvent.click(screen.getByRole('button', { name: 'Set up models' }));

    // The composer's models are read again; nothing leaves this page.
    await waitFor(() => expect(changed).toHaveBeenCalled());
    window.removeEventListener('agents.model-connections.changed', changed);
    expect(createModelAccount).toHaveBeenCalledTimes(1);
    expect(startModelSignIn).not.toHaveBeenCalled();
    expect(leaveFor).not.toHaveBeenCalled();
  });

  it('says why setting models up failed, and can be tried again', async () => {
    createModelAccount.mockRejectedValue(new Error('Your models are already being set up.'));
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          model_sign_in: {
            name: 'Example Inference',
            base_url: 'https://api.provider.example/v1',
            creates_account: true,
          },
        })}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: 'Set up models' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Your models are already being set up.',
    );
    expect(screen.getByRole('button', { name: 'Set up models' })).toBeEnabled();
  });

  it('offers no sign-in where model connections are switched off', () => {
    render(
      <ModelConnectionNotice
        config={config({
          model_connection_required: true,
          model_connections_enabled: false,
          model_sign_in: { name: 'Example Inference', base_url: 'https://api.provider.example/v1' },
        })}
      />,
    );
    expect(screen.queryByRole('button')).not.toBeInTheDocument();
  });
});
