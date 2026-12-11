// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { connectGitHub, connectGitLab } from '@/lib/api/agents';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';

import AgentsConnectedPage from './page';

// Where GitHub or GitLab sends a reader of Chinese back: the page's own words
// in Chinese, around only the product names and codes the redirect carried.

const navigation = vi.hoisted(() => ({ search: '', replace: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.search),
}));

vi.mock('@/lib/api/agents', () => ({
  connectGitHub: vi.fn(),
  connectGitLab: vi.fn(),
}));

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  navigation.search = '';
  navigation.replace.mockReset();
  vi.mocked(connectGitHub).mockReset();
  vi.mocked(connectGitLab).mockReset();
});

afterEach(cleanup);

function renderPage() {
  render(
    <LocaleProvider>
      <AgentsConnectedPage />
    </LocaleProvider>,
  );
}

/** The Latin words on the page once the names it may keep are taken out. */
function latinLeft(kept: string[]): string[] {
  let text = document.body.textContent ?? '';
  for (const name of kept) text = text.replaceAll(name, '');
  return text.match(/[A-Za-z]+/g) ?? [];
}

it('says in Chinese that the authorization was cancelled', async () => {
  navigation.search = new URLSearchParams({
    provider: 'github',
    error: 'access_denied',
    error_description: 'The user has denied your application access.',
  }).toString();

  renderPage();

  expect(await screen.findByRole('heading', { name: '无法连接 GitHub' })).toBeInTheDocument();
  expect(screen.getByText('授权已被取消或拒绝（access_denied）。')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: '返回集成' })).toHaveAttribute(
    'href',
    '/settings/integrations',
  );
  expect(latinLeft(['GitHub', 'access_denied'])).toEqual([]);
  expect(connectGitHub).not.toHaveBeenCalled();
});

it('labels an unknown provider error as unverified, in Chinese', async () => {
  navigation.search = 'provider=gitlab&error=odd_error';

  renderPage();

  expect(
    await screen.findByText('GitLab 未完成授权。来自重定向的未经核实的说明：“odd_error”'),
  ).toBeInTheDocument();
  expect(latinLeft(['GitLab', 'odd_error'])).toEqual([]);
});

it.each([
  ['provider=github&state=signed-state', 'GitHub 没有返回授权码。'],
  ['provider=gitlab&code=gitlab-code', 'GitLab 没有返回连接状态。'],
])('says in Chinese what the redirect %s left out', async (search, said) => {
  navigation.search = search;

  renderPage();

  expect(await screen.findByText(said)).toBeInTheDocument();
  expect(latinLeft(['GitHub', 'GitLab'])).toEqual([]);
  expect(connectGitHub).not.toHaveBeenCalled();
  expect(connectGitLab).not.toHaveBeenCalled();
});

it('says in Chinese that the connection did not complete when the service gave no reason', async () => {
  navigation.search = 'provider=github&code=github-code&state=signed-state';
  vi.mocked(connectGitHub).mockRejectedValue(
    new APIError('SERVICE_UNAVAILABLE', 'HTTP 502: ', 502),
  );

  renderPage();

  expect(await screen.findByText('无法完成连接。')).toBeInTheDocument();
  expect(latinLeft(['GitHub'])).toEqual([]);
});

it('says in Chinese that it is connecting', async () => {
  navigation.search = 'provider=gitlab&code=gitlab-code&state=signed-state';
  vi.mocked(connectGitLab).mockReturnValue(new Promise(() => {}));

  renderPage();

  expect(await screen.findByText('正在连接 GitLab…')).toBeInTheDocument();
});

it.each([
  [false, '安装 GitHub App', '安装 GitHub App'],
  [true, '也使用你自己的仓库', '安装到我的账号'],
])(
  'offers the App in Chinese when it reaches an organization already: %s',
  async (alreadyReaches, heading, install) => {
    navigation.search = 'provider=github&code=github-code&state=signed-state';
    vi.mocked(connectGitHub).mockResolvedValue({
      connections: alreadyReaches ? [{ installation_id: 77, account_login: 'acme' }] : [],
      repos: [],
      install_url: 'https://github.com/apps/example-agent/installations/new?state=own',
    } as never);

    renderPage();

    expect(await screen.findByRole('heading', { name: heading })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: install })).toHaveAttribute(
      'href',
      'https://github.com/apps/example-agent/installations/new?state=own',
    );
    expect(screen.getByRole('button', { name: '以后再说' })).toBeInTheDocument();
    expect(latinLeft(['GitHub', 'App', 'Agent'])).toEqual([]);
  },
);
