// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { getAgentConfig, type AgentConfigApi } from '@/lib/api/agents';
import { listKeptModels, listModelConnections } from '@/lib/api/modelConnections';
import { getSubscriptionState } from '@/lib/api/subscriptionLogins';
import { agentConfig, providedSource } from '@/test/connectionConfig';

import { ModelConnectionsLink } from '@/components/features/agents/models/ModelConnectionsLink';
import { ModelsSettingsView } from './ModelsSettingsView';
import { PROVIDED_WAIT_MS } from './ProvidedModelsCard';
import { held } from '@/test/heldRequest';
import { modelConnection } from '@/test/modelConnections';

vi.mock('@/lib/api/agents', () => ({ getAgentConfig: vi.fn() }));
vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
}));
vi.mock('@/lib/api/subscriptionLogins', () => ({
  getSubscriptionState: vi.fn(),
  forgetKeptSignIn: vi.fn(),
}));

function config(overrides: Partial<AgentConfigApi> = {}): AgentConfigApi {
  return agentConfig({
    repos: [],
    runtimes: ['codex'],
    github_connected: true,
    github_install_url: null,
    model_connections_enabled: true,
    ...overrides,
  });
}

const own = modelConnection({
  id: 'mconn_01234567890123456789012345678901',
  base_url: 'https://api.example.com/v1',
  models: ['own-model'],
  updated_at: '2026-10-27T00:00:00Z',
});

function providing(...sources: ReturnType<typeof providedSource>[]) {
  vi.mocked(getAgentConfig).mockResolvedValue(config({ provided_sources: sources }));
}

function provided() {
  return screen.findByRole('region', { name: 'Available models' });
}

function connections() {
  return screen.findByRole('region', { name: 'Personal model connections' });
}

function addConnection() {
  const header = screen.getByRole('heading', { level: 1 }).closest('header')!;
  return within(header).queryByRole('button', { name: 'Add connection' });
}

function fold(section: HTMLElement) {
  return within(section).queryByRole('button', { name: 'Personal model connections' });
}

beforeEach(() => {
  vi.mocked(getAgentConfig).mockReset();
  vi.mocked(listModelConnections).mockReset();
  vi.mocked(listModelConnections).mockResolvedValue({
    configured: true,
    enabled: true,
    checks_per_hour: 20,
    max_models: 8,
    connections: [own],
    sign_in: null,
  });
  vi.mocked(listKeptModels).mockReset().mockResolvedValue([]);
  vi.mocked(getSubscriptionState).mockReset().mockResolvedValue({ kept: [], snapshots: [] });
  window.location.hash = '';
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('the models a deployment provides, in Settings', () => {
  it('lists below them the sign-ins kept for the owner’s chats', async () => {
    providing(providedSource(['house-fast']));
    vi.mocked(getSubscriptionState).mockResolvedValue({
      kept: [{ runtime: 'codex', agent: 'Codex', account: 'ChatGPT' }],
      snapshots: [],
    });
    render(<ModelsSettingsView />);

    const kept = await screen.findByRole('region', { name: 'Your subscriptions' });
    expect(within(kept).getByText('Codex · your ChatGPT plan')).toBeInTheDocument();
    expect(
      (await provided()).compareDocumentPosition(kept) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  it('lists each by name and nothing else', async () => {
    providing(providedSource(['house-fast', 'house-open', 'house-spent']));
    render(<ModelsSettingsView />);

    const card = await provided();
    expect(
      within(card)
        .getAllByRole('listitem')
        .map((item) => item.textContent),
    ).toEqual(['house-fast', 'house-open', 'house-spent']);
    // Nothing about money or limits: the provider's key bounds them.
    expect(card).not.toHaveTextContent(/\$|5\.00|1\.80|3\.20|left today|budget|resets/i);
    expect(within(card).queryByRole('table')).not.toBeInTheDocument();
    expect(within(card).queryByText('House models')).not.toBeInTheDocument();
    expect(
      within(card)
        .getAllByRole('heading')
        .map((heading) => heading.textContent),
    ).toEqual(['Available models']);
    expect(within(card).getAllByRole('list')).toHaveLength(1);
    expect(document.body).not.toHaveTextContent(/deployment|provided/i);
  });

  it('names the sources when there are several, and leaves out one that offers no model', async () => {
    const second = { id: 'oconn_ffffffffffffffffffffffffffffffff', is_default: false };
    providing(
      providedSource(['shared-name']),
      providedSource(['shared-name'], { ...second, name: 'Second house' }),
      providedSource([], {
        ...second,
        id: 'oconn_eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee',
        name: 'Empty',
      }),
    );
    render(<ModelsSettingsView />);

    const card = await provided();
    expect(
      within(card)
        .getAllByRole('heading', { level: 3 })
        .map((heading) => heading.textContent),
    ).toEqual(['House models', 'Second house']);
    expect(within(card).getByRole('list', { name: 'House models' })).toHaveTextContent(
      'shared-name',
    );
    expect(within(card).getByRole('list', { name: 'Second house' })).toHaveTextContent(
      'shared-name',
    );
    expect(within(card).queryByText('Empty')).not.toBeInTheDocument();
  });
});

describe('the owner’s own connections, beneath provided models', () => {
  it('start folded, and open and close from their heading', async () => {
    providing(providedSource(['house-fast']));
    render(<ModelsSettingsView />);

    const section = await connections();
    const heading = fold(section)!;
    expect(heading).toHaveAttribute('aria-expanded', 'false');
    expect(within(section).queryByText('My provider')).not.toBeInTheDocument();
    const body = document.getElementById(heading.getAttribute('aria-controls')!)!;
    expect(section).toContainElement(body);
    expect(body).not.toBeVisible();
    // Read with the page, so that they are there when it opens.
    expect(listModelConnections).toHaveBeenCalledTimes(1);
    expect(within(section).queryByRole('button', { name: 'Add connection' })).toBeNull();
    expect(addConnection()).toBeInTheDocument();

    fireEvent.click(heading);
    expect(heading).toHaveAttribute('aria-expanded', 'true');
    expect(await within(section).findByText('My provider')).toBeInTheDocument();
    expect(addConnection()).toBeInTheDocument();

    fireEvent.click(heading);
    expect(heading).toHaveAttribute('aria-expanded', 'false');
    expect(within(section).getByText('My provider')).not.toBeVisible();
    expect(within(section).queryByRole('button', { name: 'Add connection' })).toBeNull();
  });

  it('open, and then open the form, from Add connection in the page’s header', async () => {
    providing(providedSource(['house-fast']));
    render(<ModelsSettingsView />);
    const section = await connections();
    const heading = fold(section)!;

    fireEvent.click(addConnection()!);
    expect(heading).toHaveAttribute('aria-expanded', 'true');
    const name = await within(section).findByLabelText('Connection name');
    expect(name).toBeVisible();
    expect(name).toHaveFocus();
    expect(listModelConnections).toHaveBeenCalledTimes(1);
    expect(addConnection()).toBeNull();
    fireEvent.click(within(section).getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(addConnection()).toHaveFocus());

    fireEvent.click(heading);
    expect(heading).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(addConnection()!);
    expect(heading).toHaveAttribute('aria-expanded', 'true');
    expect(within(section).getByLabelText('Connection name')).toBeVisible();
  });

  it('keep a half-filled form through a fold, and read the list once', async () => {
    providing(providedSource(['house-fast']));
    render(<ModelsSettingsView />);
    const section = await connections();
    const heading = fold(section)!;

    fireEvent.click(heading);
    await within(section).findByText('My provider');
    fireEvent.click(addConnection()!);
    fireEvent.change(within(section).getByLabelText('Connection name'), {
      target: { value: 'Half typed' },
    });
    fireEvent.change(within(section).getByLabelText('API key'), {
      target: { value: 'sk-not-saved-yet' },
    });

    fireEvent.click(heading);
    expect(within(section).getByLabelText('Connection name')).not.toBeVisible();
    fireEvent.click(heading);

    expect(within(section).getByLabelText('Connection name')).toHaveValue('Half typed');
    expect(within(section).getByLabelText('API key')).toHaveValue('sk-not-saved-yet');
    expect(listModelConnections).toHaveBeenCalledTimes(1);
  });

  it('arrive open from a link to them', async () => {
    providing(providedSource(['house-fast']));
    window.location.hash = '#settings-connections';
    render(<ModelsSettingsView />);

    const section = await connections();
    await waitFor(() => expect(fold(section)).toHaveAttribute('aria-expanded', 'true'));
    expect(await within(section).findByText('My provider')).toBeInTheDocument();
  });

  it('open from such a link followed on the page itself', async () => {
    providing(providedSource(['house-fast']));
    render(
      <>
        <ModelConnectionsLink>Set up a connection</ModelConnectionsLink>
        <ModelsSettingsView />
      </>,
    );
    const section = await connections();
    expect(fold(section)).toHaveAttribute('aria-expanded', 'false');

    // The router changes the fragment and remounts nothing; the test keeps
    // jsdom from navigating, as the router does.
    const link = screen.getByRole('link', { name: 'Set up a connection' });
    expect(link).toHaveAttribute('href', '/settings/models#settings-connections');
    link.addEventListener('click', (event) => event.preventDefault());
    fireEvent.click(link);

    expect(fold(section)).toHaveAttribute('aria-expanded', 'true');
    expect(await within(section).findByText('My provider')).toBeVisible();

    // Folded again, the same link opens it again though the address is unchanged.
    fireEvent.click(fold(section)!);
    fireEvent.click(link);
    expect(fold(section)).toHaveAttribute('aria-expanded', 'true');
  });

  it('open when the address comes to name them', async () => {
    providing(providedSource(['house-fast']));
    render(<ModelsSettingsView />);
    const section = await connections();
    expect(fold(section)).toHaveAttribute('aria-expanded', 'false');

    window.location.hash = '#settings-connections';
    await waitFor(() => expect(fold(section)).toHaveAttribute('aria-expanded', 'true'));
  });
});

describe('where nothing is provided', () => {
  async function unfolded() {
    render(<ModelsSettingsView />);
    const section = await connections();
    expect(fold(section)).toBeNull();
    expect(await within(section).findByText('My provider')).toBeInTheDocument();
    expect(addConnection()).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Available models' })).not.toBeInTheDocument();
  }

  it('the connections are the page, with no fold', async () => {
    providing();
    await unfolded();
  });

  it('is the same when what is provided cannot be read', async () => {
    vi.mocked(getAgentConfig).mockRejectedValue(new Error('offline'));
    await unfolded();
  });

  it('is the same where every source offers this account no model', async () => {
    providing(providedSource([]));
    await unfolded();
  });

  it('shows no provided model where model connections are switched off', async () => {
    vi.mocked(getAgentConfig).mockResolvedValue(
      config({
        model_connections_enabled: false,
        provided_sources: [providedSource(['house-fast'])],
      }),
    );
    await unfolded();
  });
});

describe('until it is known what is provided', () => {
  function pending() {
    const answer = held<AgentConfigApi>();
    vi.mocked(getAgentConfig).mockReturnValue(answer.promise);
    return (value: AgentConfigApi) => answer.resolve(value);
  }

  it('says it is loading and draws neither section, so the connections never fold under the reader', async () => {
    const answer = pending();
    render(<ModelsSettingsView />);

    expect(screen.getByRole('heading', { level: 1, name: 'Models' })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Loading');
    expect(screen.queryByRole('region')).not.toBeInTheDocument();
    expect(listModelConnections).toHaveBeenCalledTimes(1);

    answer(config({ provided_sources: [providedSource(['house-fast'])] }));
    expect(fold(await connections())).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('status')).not.toBeInTheDocument();
  });

  it('stops waiting, so a slow answer never keeps an owner from their own connections', async () => {
    vi.useFakeTimers();
    const answer = pending();
    render(<ModelsSettingsView />);

    await act(() => vi.advanceTimersByTimeAsync(PROVIDED_WAIT_MS - 1));
    expect(screen.queryByRole('region')).not.toBeInTheDocument();

    await act(() => vi.advanceTimersByTimeAsync(1));
    const section = screen.getByRole('region', { name: 'Personal model connections' });
    expect(fold(section)).toBeNull();
    expect(within(section).getByText('My provider')).toBeVisible();
    expect(screen.queryByRole('region', { name: 'Available models' })).not.toBeInTheDocument();

    fireEvent.click(addConnection()!);
    answer(config({ provided_sources: [providedSource(['house-fast'])] }));
    await act(() => vi.advanceTimersByTimeAsync(0));

    expect(screen.getByRole('region', { name: 'Available models' })).toHaveTextContent(
      'house-fast',
    );
    expect(fold(section)).toHaveAttribute('aria-expanded', 'true');
    expect(within(section).getByLabelText('Connection name')).toBeVisible();
    expect(listModelConnections).toHaveBeenCalledTimes(1);
  });
});
