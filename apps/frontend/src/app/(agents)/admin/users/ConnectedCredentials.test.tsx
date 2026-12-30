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

/** The row of one kind of credential. */
const row = (kind: string) =>
  within(screen.getByRole('region')).getByText(kind).closest('summary')!;
/** The entry named `name`, with the details of its kind unfolded. */
function entry(kind: string, name: string): HTMLElement {
  const summary = row(kind);
  const details = summary.closest('details')!;
  if (!details.open) fireEvent.click(summary);
  return within(details).getByText(name, { selector: 'li li span' }).closest('li ul li')!;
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
    await screen.findByText('Model API keys');
    expect(admin.listAccountCredentials).toHaveBeenCalledWith('01OWNER', expect.any(AbortSignal));

    // A row for each kind: the name of a single one, else how many there are.
    expect(row('Model API keys')).toHaveTextContent(/^Model API keys2, 1 off$/);
    expect(row('Kept agent sign-ins')).toHaveTextContent('Codex');
    expect(row('GitHub')).toHaveTextContent('octo');
    expect(row('MCP connections')).toHaveTextContent('Linear');
    expect(row('SSH servers')).toHaveTextContent('build-box');
    expect(within(region).getByText('GitLab').closest('li')).toHaveTextContent(/^GitLabNone$/);

    // What withdrawing, suspending or deleting the account does to them.
    expect(openAbout('Connected credentials')).toHaveTextContent(
      'Withdrawing access, suspending or closing the account ends all use of them, but they stay stored until it is erased',
    );

    const key = entry('Model API keys', 'Lab key');
    expect(key).toHaveTextContent('https://provider.example/v1');
    const time = (item: HTMLElement, label: string) =>
      within(item).getByText(label).closest('dt')!.nextElementSibling!.querySelector('time');
    expect(time(key, 'Added')).toHaveAttribute('dateTime', ADDED);
    expect(time(key, 'Last used')).toHaveAttribute('dateTime', USED);
    expect(within(key).queryByText('Off')).toBeNull();
    // Turned off: said so, and why it matters on hover.
    const old = entry('Model API keys', 'Old key');
    expect(within(old).getByText('Off')).toHaveAttribute(
      'title',
      expect.stringMatching(/^Not used while off/),
    );
    expect(old).toHaveTextContent('No run yet');

    // A kept sign-in: the agent, its vendor plan, and when its copy was stored.
    const codex = entry('Kept agent sign-ins', 'Codex');
    expect(codex).toHaveTextContent('ChatGPT plan');
    expect(within(codex).getByText('Stored').closest('[title]')).toHaveAttribute(
      'title',
      expect.stringMatching(/current copy/),
    );
    expect(time(codex, 'Last used')).toHaveAttribute('dateTime', USED);

    // Nothing records when GitHub, MCP or SSH credentials were used.
    expect(entry('GitHub', 'octo')).toHaveTextContent('Not recorded');
    expect(entry('MCP connections', 'Linear')).toHaveTextContent('sk****yz');
    const server = entry('SSH servers', 'build-box');
    expect(server).toHaveTextContent('deploy@203.0.113.5:22');
    expect(server).toHaveTextContent('SHA256:0123456789abcdefABCDEF');
    expect(within(key).getByText('Last used').closest('[title]')).toHaveAttribute(
      'title',
      expect.stringMatching(/^When the newest run on it started/),
    );
  });

  it('says that a single one is off without being unfolded', async () => {
    vi.mocked(admin.listAccountCredentials).mockResolvedValue({
      credentials: [credential('mcp', { name: 'Linear', enabled: false })],
    });
    render(<ConnectedCredentials onDenied={vi.fn()} accountId="01OWNER" />);
    await screen.findByText('MCP connections');
    expect(within(row('MCP connections')).getByText('Off')).toBeInTheDocument();
  });

  it('says None once when the account connected nothing', async () => {
    vi.mocked(admin.listAccountCredentials).mockResolvedValue({ credentials: [] });
    render(<ConnectedCredentials onDenied={vi.fn()} accountId="01OWNER" />);
    expect(await screen.findByText('None')).toBeInTheDocument();
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByText('GitHub')).toBeNull();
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
    await screen.findByText('Model API keys');
    fireEvent.click(screen.getByRole('button', { name: '简体中文' }));
    const region = screen.getByRole('region', { name: '已连接的凭据' });
    expect(row('模型 API 密钥')).toHaveTextContent('2');
    expect(within(region).getByText('GitLab').closest('li')).toHaveTextContent('无');
    expect(entry('保存的 agent 登录', 'Codex')).toHaveTextContent('ChatGPT 套餐');
    expect(entry('模型 API 密钥', 'Lab key')).toHaveTextContent('12月20日');
    expect(entry('GitHub', 'octo')).toHaveTextContent('未记录');
    fireEvent.click(within(region).getByRole('button', { name: '关于已连接的凭据' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('撤销权限、停用或关闭该账号后');
  });
});
