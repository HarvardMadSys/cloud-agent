// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { useLocale } from '@/components/providers';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { chooseOption } from '@/components/ui/__tests__/select';
import * as api from '@/lib/api/mcp';
import { mcpServiceEn } from '@/lib/i18n/dictionaries/mcpService';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { answerConfirmations } from '@/test/dialogs';
import { englishLeft } from '@/test/englishLeft';
import { mcpConnection, mcpImportDraft } from '@/test/mcp';
import { McpConnectionsSection, type McpAuthorizationResult } from './McpConnectionsSection';

vi.mock('@/lib/api/mcp', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api/mcp')>()),
  listMcpConnections: vi.fn(),
  testMcpConnection: vi.fn(),
  disconnectMcpConnection: vi.fn(),
  authorizeMcpConnection: vi.fn(),
  setMcpConnectionEnabled: vi.fn(),
  listMcpCatalog: vi.fn(),
  previewMcpImport: vi.fn(),
  saveMcpImport: vi.fn(),
}));

const wiki = mcpConnection({
  id: 3,
  label: 'Team wiki',
  url: 'https://wiki.example.com/mcp',
  account_label: 'wiki-bot',
  server_name: 'wiki',
  resource_count: 1,
  prompt_count: 2,
});
const browser = mcpConnection({
  id: 4,
  label: 'Browser',
  location: 'sandbox',
  transport: 'stdio',
  argv: ['npx', 'browser-mcp'],
  auth_kind: 'none',
  has_credential: false,
  server_name: null,
});
const templates: api.McpTemplateApi[] = [
  {
    name: 'github',
    label: 'GitHub',
    description: mcpServiceEn['mcpService.github'],
    url: 'https://api.githubcopilot.com/mcp/',
    transport: 'streamable-http',
    auth_kind: 'static',
    notes: [],
    documentation_url: 'https://github.com/github/github-mcp-server',
  },
  {
    name: 'slack',
    label: 'Slack',
    description: mcpServiceEn['mcpService.slack'],
    url: 'https://mcp.slack.com/mcp',
    transport: 'streamable-http',
    auth_kind: 'oauth',
    notes: [mcpServiceEn['mcpService.slackNote']],
    documentation_url: 'https://docs.slack.dev/ai/slack-mcp-server/',
  },
];
const entry: api.McpCatalogEntryApi = {
  name: 'com.example/docs',
  label: 'Example docs',
  description: 'Team knowledge',
  version: '1.0.0',
  website_url: 'https://docs.example.com',
  configurations: [
    {
      label: 'Main endpoint',
      json: JSON.stringify({ mcpServers: { Docs: { url: 'https://docs.example.com/mcp' } } }),
    },
  ],
};
/** Names, addresses, code and other people's words, which no language changes. */
const KEPT = [
  ...['EN', 'MCP Registry', 'MCP', 'Agent', 'Fork', 'OAuth', 'URI', 'URL', 'ID', 'JSON', 'TOML'],
  ...['GitHub', 'Slack', 'Google Drive', 'Marketplace', 'Bearer', 'Registry'],
  ...['Contents', 'Pull requests', wiki.label, wiki.server_name!, wiki.server_version!],
  ...[wiki.url!, wiki.account_label!, wiki.protocol_version!, browser.label, 'npx browser-mcp'],
  ...templates.map((template) => template.url),
  ...[entry.name, entry.label, entry.description, 'mcp.json'],
  ...['streamable-http', 'header', 'https://docs.example.com/mcp', 'docs', 'API_KEY'],
];

const COUNTS = { tool_count: 0, resource_count: 0, prompt_count: 0 };

beforeAll(async () => void (await loadDictionary('zh-CN')));
beforeEach(() => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.mocked(api.listMcpConnections).mockResolvedValue({ connections: [wiki, browser], templates });
  vi.mocked(api.listMcpCatalog).mockResolvedValue({
    entries: [entry, { ...entry, name: 'com.example/more', label: 'docs', configurations: [] }],
    total: 1200,
    next_offset: 24,
    synced_at: '2026-10-11T12:00:00Z',
    stale: true,
  });
});
afterEach(() => {
  cleanup();
  localStorage.clear();
  vi.useRealTimers();
  vi.resetAllMocks();
});

/** The example in the JSON box is there to copy. */
function english(): string[] {
  const code = [...document.querySelectorAll('textarea')];
  return englishLeft(document.body, [
    ...KEPT,
    ...code.flatMap((box) => [box.placeholder, box.value]),
  ]);
}
const press = (name: string) => fireEvent.click(screen.getByRole('button', { name }));

function Language() {
  const { setLocale } = useLocale();
  return <button onClick={() => setLocale('en')}>EN</button>;
}

async function show(result?: McpAuthorizationResult) {
  render(
    <LocaleProvider>
      <McpConnectionsSection authorizationResult={result} />
      <Language />
    </LocaleProvider>,
  );
  await screen.findByText(wiki.label);
}

it('lists the servers and their details in Chinese', async () => {
  await show();
  expect(document.querySelector('[lang="en"]')).toBeNull();
  expect(screen.getByText('2 个工具 · 1 个资源 · 2 个提示词')).toBeVisible();
  expect(screen.getByText('npx browser-mcp · 对话使用过它之后，才会显示它的工具')).toBeVisible();
  press('服务器详情：Team wiki');
  expect(screen.getByText('已保存的凭据')).toBeVisible();
  expect(english()).toEqual([]);
});

it('says in Chinese what a change did, and again in English after a change of language', async () => {
  const passed = { ok: true, error_kind: 'none' as const, message: '', ...COUNTS };
  const started = { ...passed, message: mcpServiceEn['mcpService.startsWithChat'] };
  vi.mocked(api.testMcpConnection)
    .mockResolvedValueOnce(started)
    .mockResolvedValueOnce({ ...passed, tool_count: 1 });
  await show();
  fireEvent.click(screen.getAllByRole('button', { name: '刷新工具' })[1]);
  expect(await screen.findByText(/^Browser：此服务器随对话启动。/)).toBeVisible();
  expect(english()).toEqual([]);
  fireEvent.click(screen.getAllByRole('button', { name: '刷新工具' })[0]);
  expect(await screen.findByText('已连接 Team wiki。1 个工具。')).toBeVisible();
  press('EN');
  expect(await screen.findByText('Team wiki connected. 1 tool.')).toBeVisible();
});

it('asks in Chinese before it disconnects a server, and says when it could not', async () => {
  answerConfirmations();
  vi.mocked(api.disconnectMcpConnection).mockRejectedValue(null);
  await show();
  press('服务器详情：Team wiki');
  press('断开连接');
  expect(await screen.findByRole('alert')).toHaveTextContent('无法断开该服务器。');
  expect(english()).toEqual([]);
});

it('says in Chinese why a sign-in did not finish', async () => {
  await show({ ok: false, connectionId: '3', message: 'that connection was removed' });
  expect(await screen.findByRole('alert')).toHaveTextContent('该连接已被移除。');
});

it('asks for an OAuth client in Chinese', async () => {
  vi.mocked(api.listMcpConnections).mockResolvedValue({
    connections: [{ ...wiki, has_credential: false }],
    templates,
  });
  vi.mocked(api.authorizeMcpConnection).mockResolvedValue({
    needs_client_id: true,
    message: mcpServiceEn['mcpService.clientAndSecretRequired'],
    redirect_uri: 'https://docs.example.com/mcp',
    authorization_url: null,
  });
  await show();
  press('登录');
  expect(await screen.findByText(/^此服务器不支持自动注册客户端/)).toBeVisible();
  expect(screen.getByLabelText('OAuth 客户端 ID')).toBeVisible();
  expect(english()).toEqual([]);
});

it('adds a well-known server in Chinese', async () => {
  await show();
  press('添加服务器');
  press('GitHub');
  expect(screen.getByText('三步连接 GitHub')).toBeVisible();
  expect(english()).toEqual([]);
  press('Slack');
  expect(screen.getByText(/^Slack 需要已注册的内部应用/)).toBeVisible();
  expect(english()).toEqual([]);
});

it('shows the directory in Chinese', async () => {
  await show();
  press('添加服务器');
  press('MCP 目录');
  await screen.findByRole('button', { name: entry.label });
  press('所有服务器');
  expect(await screen.findByText('1,200 个服务器')).toBeVisible();
  expect(english()).toEqual([]);
  press(entry.label);
  chooseOption(screen.getByRole('combobox', { name: '身份验证' }), 'Bearer 访问令牌');
  expect(english()).toEqual([]);
});

it('reads a pasted configuration in Chinese', async () => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.mocked(api.previewMcpImport).mockResolvedValue({
    saved: [],
    rejected: [{ name: '', reason: 'docs' }],
    drafts: [
      mcpImportDraft({
        headers: ['docs'],
        secrets: [
          { name: 'API_KEY', target: 'header', value: mcpServiceEn['mcpService.notProvided'] },
        ],
      }),
    ],
  });
  vi.mocked(api.saveMcpImport).mockResolvedValue({ saved: [], rejected: [], drafts: [] });
  await show();
  press('添加服务器');
  press('JSON 配置');
  press('网址示例');
  await act(async () => vi.advanceTimersByTimeAsync(400));
  expect(await screen.findByText('找到 1 个服务器')).toBeVisible();
  expect(screen.getByText('MCP 服务器：docs')).toBeVisible();
  expect(english()).toEqual([]);
  fireEvent.change(screen.getByLabelText('docs · API_KEY 的值'), { target: { value: 'x' } });
  press('添加 1 个服务器');
  expect(await screen.findByText('没有添加任何服务器。')).toBeVisible();
});
