// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RunSettings } from '@/components/features/agents/composer/RunSettings';
import { useNewModels } from '@/components/features/agents/composer/useNewModels';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as api from '@/lib/api/modelConnections';
import { agentConfig } from '@/test/connectionConfig';
import { connectionList } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';
import { DISMISSED_KEPT_MODELS } from './newModels';

// The new models in Settings → Models: marked New where the composer's run
// settings chip shows its dot for them, and the place the panel's link lands.
// The calls are mocked; the rest is real.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
}));

function connection(key: string, name: string): api.ModelConnection {
  return {
    id: `mconn_${key.repeat(32)}`,
    name,
    base_url: 'https://models.example/v1',
    models: [`${key}-listed`],
    enabled: true,
    has_api_key: true,
    runtimes: ['codex'],
    model_status: [],
    created_at: '2026-10-27T00:00:00Z',
    updated_at: '2026-10-27T00:00:00Z',
    relayed: true,
  };
}

const first = connection('a', 'Example Inference');
const second = connection('b', 'Second Inference');

function offer(on: api.ModelConnection, models: string[]): api.KeptModelOffer {
  return { connection_id: on.id, connection_name: on.name, models, room: 10 };
}

/** The new task's run settings chip, closed, as the composer draws it. */
function ComposerChip() {
  const config = agentConfig({ model_connections_enabled: true, kept_models: true });
  const { unseen } = useNewModels(config, false, false);
  return (
    <RunSettings open={false} onOpenChange={() => undefined} unseen={unseen} summary={['Codex']}>
      {null}
    </RunSettings>
  );
}

function renderSettings({ folded = false } = {}) {
  return render(
    <LocaleProvider>
      <ModelConnectionsSettings folded={folded} />
    </LocaleProvider>,
  );
}

/** Each offered model's row in `group`: its id, and New where it is one. */
function rows(group: HTMLElement) {
  return within(group)
    .getAllByRole('listitem')
    .map((row) => [...row.querySelectorAll('span')].map((part) => part.textContent).join(' '));
}

/** What the page scrolled into view, in order. */
const scrolled: Element[] = [];

/** Sets the address's fragment, once the `hashchange` it queues has fired. */
async function goTo(hash: string) {
  window.location.hash = hash;
  await act(() => new Promise((resolve) => setTimeout(resolve, 0)));
}

beforeEach(async () => {
  vi.resetAllMocks();
  localStorage.clear();
  await goTo('');
  scrolled.length = 0;
  Element.prototype.scrollIntoView = function (this: Element) {
    scrolled.push(this);
  };
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([first]));
  vi.mocked(api.listKeptModels).mockResolvedValue([offer(first, ['kept-b', 'kept-c'])]);
});
afterEach(cleanup);

describe('new models in Settings → Models', () => {
  it('are marked New, unless seen in the composer in this browser, as its chip’s dot counts them', async () => {
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(['kept-c']));
    render(
      <LocaleProvider>
        <ComposerChip />
        <ModelConnectionsSettings />
      </LocaleProvider>,
    );

    const group = await screen.findByRole('group', {
      name: 'Also available on Example Inference',
    });
    expect(rows(group)).toEqual(['kept-b New', 'kept-c']);
    // Both still offered here, with what adding costs.
    expect(within(group).getByRole('button', { name: 'Add kept-b' })).toBeEnabled();
    expect(within(group).getByRole('button', { name: 'Add kept-c' })).toBeEnabled();
    expect(group).toHaveTextContent('your provider may bill those few requests');
    // The chip's dot is for the one model marked New.
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Agent, model and reasoning' }),
      ).toHaveAccessibleDescription('Codex New models available'),
    );
  });

  it('are where the composer’s link lands: the section opens, then the first new ones come into view', async () => {
    let answer!: (offers: api.KeptModelOffer[]) => void;
    vi.mocked(api.listKeptModels).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    // The first card's offer is set aside; the second card's is new.
    localStorage.setItem(DISMISSED_KEPT_MODELS, JSON.stringify(['kept-b']));
    vi.mocked(api.listModelConnections).mockResolvedValue(connectionList([first, second]));
    await goTo('#settings-new-models');
    renderSettings({ folded: true });

    const section = screen.getByRole('region', { name: 'Personal model connections' });
    expect(
      within(section).getByRole('button', { name: 'Personal model connections' }),
    ).toHaveAttribute('aria-expanded', 'true');
    expect(scrolled).toEqual([section]);
    await screen.findByRole('article', { name: second.name });

    await act(async () => answer([offer(first, ['kept-b']), offer(second, ['kept-d'])]));

    const landed = screen.getByRole('group', { name: 'Also available on Second Inference' });
    expect(scrolled).toEqual([section, landed]);
    expect(rows(landed)).toEqual(['kept-d New']);
    // Once: what is drawn later does not move the page again.
    vi.mocked(api.listKeptModels).mockResolvedValue([offer(second, ['kept-d', 'kept-e'])]);
    act(() => window.dispatchEvent(new Event('agents.model-connections.changed')));
    await screen.findByRole('button', { name: 'Add kept-e' });
    expect(scrolled).toEqual([section, landed]);
  });

  it('do not move the page once the owner has scrolled while the offers were read', async () => {
    let answer!: (offers: api.KeptModelOffer[]) => void;
    vi.mocked(api.listKeptModels).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    await goTo('#settings-new-models');
    renderSettings();
    await screen.findByRole('article', { name: first.name });
    await waitFor(() => expect(api.listKeptModels).toHaveBeenCalled());

    fireEvent.wheel(window);
    await act(async () => answer([offer(first, ['kept-b'])]));

    expect(
      await screen.findByRole('group', { name: 'Also available on Example Inference' }),
    ).toBeInTheDocument();
    expect(scrolled.some((element) => element.getAttribute('role') === 'group')).toBe(false);
  });

  it('are not scrolled to from a link to the connections themselves', async () => {
    await goTo('#settings-connections');
    renderSettings({ folded: true });

    await screen.findByRole('group', { name: 'Also available on Example Inference' });

    expect(scrolled).toEqual([screen.getByRole('region', { name: 'Personal model connections' })]);
  });
});
