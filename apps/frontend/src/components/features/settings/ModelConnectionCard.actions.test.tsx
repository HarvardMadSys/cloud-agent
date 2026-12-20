// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import * as api from '@/lib/api/modelConnections';
import { connectionList } from '@/test/modelConnections';
import { ModelConnectionsSettings } from './ModelConnectionsSettings';

// A connection card shows Edit and Disable; Delete is in its More menu, and
// its reasoning levels and their refresh are behind Details, closed until
// opened. The calls are mocked; the rest is real.

vi.mock('@/lib/api/modelConnections', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/modelConnections')>()),
  listModelConnections: vi.fn(),
  listKeptModels: vi.fn(),
  updateModelConnection: vi.fn(),
  deleteModelConnection: vi.fn(),
  refreshModelConnectionEfforts: vi.fn(),
}));

function ready(model: string): api.ModelStatus {
  return {
    model,
    status: 'ready',
    category: null,
    message: '',
    runtimes: ['codex'],
    paths: [],
    protocols: {},
    checked_at: '2026-10-28T00:00:00Z',
    efforts: {},
    efforts_checked_at: null,
    agent_efforts: { codex: { status: 'supported', levels: ['low', 'high'], reason: '' } },
  };
}

function connection(key: string, name: string): api.ModelConnection {
  return {
    id: `mconn_${key.repeat(32)}`,
    name,
    base_url: 'https://provider.example/v1',
    models: [`${key}-model`],
    enabled: true,
    has_api_key: true,
    runtimes: ['codex'],
    model_status: [ready(`${key}-model`)],
    created_at: '2026-10-28T00:00:00Z',
    updated_at: '2026-10-28T00:00:00Z',
  };
}

const first = connection('a', 'First provider');
const second = connection('b', 'Second provider');

function show(...connections: api.ModelConnection[]) {
  vi.mocked(api.listModelConnections).mockResolvedValue(connectionList(connections));
  render(
    <LocaleProvider>
      <ModelConnectionsSettings />
    </LocaleProvider>,
  );
}

const card = (name: string) => screen.getByRole('article', { name });
const more = (name: string) =>
  within(card(name)).getByRole('button', { name: `More actions for ${name}` });
const details = (name: string) => within(card(name)).getByRole('button', { name: 'Details' });
const LEVELS = 'Reasoning levels: Auto, Low, High';

beforeEach(() => {
  vi.resetAllMocks();
  localStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'en');
  vi.mocked(api.listKeptModels).mockResolvedValue([]);
});
afterEach(cleanup);

describe('the More menu', () => {
  it('opens from the keyboard on Delete, and Escape closes it with focus back on More', async () => {
    show(first);
    await screen.findByRole('article', { name: first.name });
    const button = more(first.name);
    expect(button).toHaveAttribute('aria-haspopup', 'menu');
    expect(button).toHaveAttribute('aria-expanded', 'false');

    act(() => button.focus());
    fireEvent.keyDown(button, { key: 'ArrowDown' });
    const menu = within(card(first.name)).getByRole('menu', {
      name: `More actions for ${first.name}`,
    });
    expect(button).toHaveAttribute('aria-expanded', 'true');
    expect(button).toHaveAttribute('aria-controls', menu.id);
    expect(
      within(menu)
        .getAllByRole('menuitem')
        .map((item) => item.textContent),
    ).toEqual(['Delete']);
    expect(within(menu).getByRole('menuitem', { name: 'Delete' })).toHaveFocus();

    fireEvent.keyDown(within(menu).getByRole('menuitem', { name: 'Delete' }), { key: 'Escape' });
    expect(within(card(first.name)).queryByRole('menu')).toBeNull();
    expect(button).toHaveFocus();
    expect(within(card(first.name)).queryByRole('group', { name: 'Confirm' })).toBeNull();
  });

  it('keeps Delete’s confirmation: choosing it sends nothing until Confirm', async () => {
    vi.mocked(api.deleteModelConnection).mockResolvedValue();
    show(first, second);
    await screen.findByRole('article', { name: second.name });

    fireEvent.click(more(first.name));
    fireEvent.click(within(card(first.name)).getByRole('menuitem', { name: 'Delete' }));

    const confirm = within(card(first.name)).getByRole('group', { name: 'Confirm' });
    expect(confirm).toHaveTextContent(/does not revoke the key at your provider/);
    expect(api.deleteModelConnection).not.toHaveBeenCalled();
    // The other card's menu is its own.
    expect(within(card(second.name)).queryByRole('group', { name: 'Confirm' })).toBeNull();
    fireEvent.click(within(confirm).getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(api.deleteModelConnection).toHaveBeenCalledWith(first.id));
    await waitFor(() => expect(screen.queryByRole('article', { name: first.name })).toBeNull());
  });

  it('waits while another action on the card runs', async () => {
    let answer!: (value: api.ModelConnection) => void;
    vi.mocked(api.updateModelConnection).mockReturnValue(
      new Promise((resolve) => {
        answer = resolve;
      }),
    );
    show(first);
    fireEvent.click(await screen.findByRole('button', { name: 'Disable' }));
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(more(first.name)).toHaveAttribute('aria-disabled', 'true');
    fireEvent.click(more(first.name));
    expect(within(card(first.name)).queryByRole('menu')).toBeNull();

    await act(async () => answer({ ...first, enabled: false, updated_at: 'disabled' }));
    expect(more(first.name)).toHaveAttribute('aria-disabled', 'false');
  });
});

describe('Details', () => {
  it('is closed at first: the card lists each model and its agents, not their levels', async () => {
    show(first);
    await screen.findByRole('article', { name: first.name });

    const toggle = details(first.name);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    const region = document.getElementById(toggle.getAttribute('aria-controls')!)!;
    expect(region).not.toBeVisible();
    expect(card(first.name)).toHaveTextContent('Works with Codex');
    expect(card(first.name)).not.toHaveTextContent('Reasoning levels');
    expect(
      within(card(first.name)).queryByRole('button', { name: 'Refresh reasoning levels' }),
    ).toBeNull();

    fireEvent.click(toggle);

    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(region).toBeVisible();
    expect(region).toHaveAccessibleName('Details');
    expect(within(region).getByText(LEVELS)).toBeVisible();
    expect(within(region).getByRole('button', { name: 'Refresh reasoning levels' })).toBeEnabled();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(region).not.toBeVisible();
    expect(card(first.name)).not.toHaveTextContent('Reasoning levels');
  });

  it('stays open on the card drawn for a refresh’s answer, and each card’s is its own', async () => {
    vi.mocked(api.refreshModelConnectionEfforts).mockResolvedValue({
      ...first,
      updated_at: 'refreshed',
    });
    show(first, second);
    await screen.findByRole('article', { name: second.name });

    fireEvent.click(details(first.name));
    fireEvent.click(
      within(card(first.name)).getByRole('button', { name: 'Refresh reasoning levels' }),
    );

    // The answer draws the card anew.
    await waitFor(() =>
      expect(within(card(first.name)).getByRole('status')).toHaveTextContent(
        'Checked again: the provider declares the same reasoning levels.',
      ),
    );
    expect(details(first.name)).toHaveAttribute('aria-expanded', 'true');
    expect(within(card(first.name)).getByText(LEVELS)).toBeVisible();
    expect(details(second.name)).toHaveAttribute('aria-expanded', 'false');
  });
});
