// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, within, waitFor } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as admin from '@/lib/api/accountAdmin';
import type { ConnectedCredential } from '@/lib/api/accountAdmin';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { LanguageMenu } from '@/test/locale';
import { openAbout } from '../aboutTestFixtures';
import { ConnectedCredentials } from './ConnectedCredentials';

vi.mock('@/lib/api/accountAdmin', () => ({ listAccountCredentials: vi.fn() }));

// Noon UTC is the same calendar day in every time zone the tests may run in.
const ADDED = '2026-12-01T12:00:00Z';
const USED = '2026-12-20T12:00:00Z';

function credential(kind: ConnectedCredential['kind'], more: Partial<ConnectedCredential>) {
  return {
    kind,
    id: `${kind}-1`,
    name: kind,
    provider: null,
    identifier: null,
    enabled: true,
    added_at: ADDED,
    last_used_at: null,
    ...more,
  } satisfies ConnectedCredential;
}

const everything: ConnectedCredential[] = [
  credential('model_key', {
    name: 'Lab key',
    provider: 'https://provider.example/v1',
    last_used_at: USED,
  }),
  credential('model_key', {
    id: 'model_key-2',
    name: 'Old key',
    provider: 'https://other.example/v1',
    enabled: false,
  }),
  credential('kept_sign_in', { name: 'Codex', provider: 'ChatGPT', last_used_at: USED }),
  credential('github', { name: 'octo' }),
  credential('mcp', {
    name: 'Linear',
    provider: 'https://mcp.example/linear',
    identifier: 'sk****yz',
  }),
  credential('ssh_server', {
    name: 'build-box',
    provider: 'deploy@203.0.113.5:22',
    identifier: 'SHA256:0123456789abcdefABCDEF',
  }),
];

/** The entry whose name is `name`. */
function entry(name: string): HTMLElement {
  return screen.getByText(name, { exact: true }).closest('li')!;
}

beforeAll(async () => {
  await loadDictionary('zh-CN');
});
beforeEach(() => {
  vi.resetAllMocks();
  window.localStorage.clear();
});
afterEach(() => cleanup());

describe("an account's connected credentials", () => {
  it('lists each kind under its heading, by what tells it apart, with its days', async () => {
    vi.mocked(admin.listAccountCredentials).mockResolvedValue({ credentials: everything });
    render(<ConnectedCredentials onDenied={vi.fn()} accountId="01OWNER" />);
    const region = screen.getByRole('region', { name: 'Connected credentials' });
    expect(within(region).getByRole('status')).toHaveTextContent('Loading connected credentials…');
    await screen.findByText('Lab key');
    expect(admin.listAccountCredentials).toHaveBeenCalledWith('01OWNER', expect.any(AbortSignal));

    // One heading per kind it has, with how many; none for a kind it lacks.
    expect(
      within(region)
        .getAllByRole('heading', { level: 3 })
        .map((heading) => heading.textContent),
    ).toEqual([
      'Model API keys (2)',
      'Kept agent sign-ins (1)',
      'GitHub (1)',
      'MCP connections (1)',
      'SSH servers (1)',
    ]);
    expect(within(region).queryByText(/^GitLab/)).toBeNull();

    // What withdrawing, suspending or deleting the account does to them.
    expect(openAbout('Connected credentials')).toHaveTextContent(
      'Withdrawing access, suspending or closing the account ends all use of them, but they stay stored until it is erased',
    );

    const key = entry('Lab key');
    expect(key).toHaveTextContent('https://provider.example/v1');
    expect(within(key).getByText('12/1/2026')).toBeInTheDocument();
    expect(within(key).getByText('12/20/2026')).toHaveAttribute('dateTime', USED);
    expect(within(key).queryByText('Off')).toBeNull();
    // Turned off: said so, and why it matters on hover.
    expect(within(entry('Old key')).getByText('Off')).toHaveAttribute(
      'title',
      expect.stringMatching(/^Not used while off/),
    );
    expect(entry('Old key')).toHaveTextContent('No run yet');

    // A kept sign-in: the agent, its vendor plan, and when its copy was stored.
    const codex = entry('Codex');
    expect(codex).toHaveTextContent('ChatGPT plan');
    expect(within(codex).getByText('Stored')).toHaveAttribute(
      'title',
      expect.stringMatching(/current copy/),
    );
    expect(within(codex).getByText('12/20/2026')).toBeInTheDocument();

    // Nothing records when GitHub, MCP or SSH credentials were used.
    expect(entry('octo')).toHaveTextContent('Not recorded');
    expect(entry('Linear')).toHaveTextContent('sk****yz');
    expect(entry('build-box')).toHaveTextContent('deploy@203.0.113.5:22');
    expect(entry('build-box')).toHaveTextContent('SHA256:0123456789abcdefABCDEF');
    expect(within(key).getByText('Last used')).toHaveAttribute(
      'title',
      expect.stringMatching(/^When the newest run on it started/),
    );
  });

  it('says so when the account connected nothing', async () => {
    vi.mocked(admin.listAccountCredentials).mockResolvedValue({ credentials: [] });
    render(<ConnectedCredentials onDenied={vi.fn()} accountId="01OWNER" />);
    expect(await screen.findByText(/^Nothing connected: no model API keys/)).toBeInTheDocument();
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByRole('heading', { level: 3 })).toBeNull();
  });

  it('says why when the list cannot be read', async () => {
    vi.mocked(admin.listAccountCredentials).mockRejectedValue(
      new APIError('internal', 'The account service is unavailable.', 500),
    );
    render(<ConnectedCredentials onDenied={vi.fn()} accountId="01OWNER" />);
    expect(await screen.findByText('The account service is unavailable.')).toBeInTheDocument();
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('tells the page when administrator access has been lost', async () => {
    vi.mocked(admin.listAccountCredentials).mockRejectedValue(
      new APIError('forbidden', 'Administrator access required.', 403),
    );
    const onDenied = vi.fn();
    render(<ConnectedCredentials onDenied={onDenied} accountId="01OWNER" />);
    await waitFor(() => expect(onDenied).toHaveBeenCalledTimes(1));
  });

  it("follows the administrator's language", async () => {
    vi.mocked(admin.listAccountCredentials).mockResolvedValue({ credentials: everything });
    render(
      <LocaleProvider>
        <LanguageMenu />
        <ConnectedCredentials onDenied={vi.fn()} accountId="01OWNER" />
      </LocaleProvider>,
    );
    await screen.findByText('Lab key');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    const region = screen.getByRole('region', { name: '已连接的凭据' });
    expect(within(region).getByRole('heading', { name: '模型 API 密钥 (2)' })).toBeInTheDocument();
    expect(entry('Codex')).toHaveTextContent('ChatGPT 套餐');
    expect(within(entry('Lab key')).getByText('2026/12/20')).toBeInTheDocument();
    expect(entry('octo')).toHaveTextContent('未记录');
    fireEvent.click(within(region).getByRole('button', { name: '关于已连接的凭据' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('撤销权限、停用或关闭该账号后');
  });
});
