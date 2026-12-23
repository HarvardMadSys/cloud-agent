// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as client from '@/lib/api/client';
import { LOCALE_STORAGE_KEY, type Locale } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import AgentsConnectedPage from './page';

// Why the service would not finish a GitHub or GitLab authorization, in the
// reader's language: the refusals with a code of their own are the client's
// words for that code; any other keeps the service's words.

const navigation = vi.hoisted(() => ({ search: '', replace: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.search),
}));

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  sessionStorage.clear();
  navigation.replace.mockReset();
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

/** The page back from `provider`, whose authorization the service refuses with `body`. */
async function refused(locale: Locale, provider: string, status: number, body: unknown) {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  navigation.search = `provider=${provider}&code=the-code&state=signed-state`;
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(Response.json(body, { status }));
  render(
    <LocaleProvider>
      <AgentsConnectedPage />
    </LocaleProvider>,
  );
}

const typed = (type: string, message: string) => ({ detail: { error: { type, message } } });
const EXPIRED = 'The source-control authorization expired or is invalid.';
const BUSY =
  'Earlier connection changes are still in progress. Nothing was changed. Start connecting again in a minute.';
const FAILED = 'The source-control authorization could not be completed. Please try again.';

it.each([
  ['github', 'oauth_state_invalid', EXPIRED, '代码托管授权已过期或无效。'],
  ['gitlab', 'oauth_state_invalid', EXPIRED, '代码托管授权已过期或无效。'],
  ['github', 'source_control_connect_failed', FAILED, '无法完成代码托管授权，请重试。'],
  ['gitlab', 'source_control_connect_failed', FAILED, '无法完成代码托管授权，请重试。'],
])('says why %s was refused (%s) in Chinese', async (provider, type, message, said) => {
  await refused('zh-CN', provider, 400, typed(type, message));
  expect(await screen.findByText(said)).toBeInTheDocument();
  expect(screen.queryByText(message)).not.toBeInTheDocument();
});

it('says in Chinese that the change did not get its turn', async () => {
  await refused('zh-CN', 'github', 503, typed('source_control_busy', BUSY));
  expect(await screen.findByText(/请一分钟后重新开始连接。$/)).toBeInTheDocument();
  expect(screen.queryByText(BUSY)).not.toBeInTheDocument();
});

it('says the same refusal in English on an English page', async () => {
  await refused('en', 'github', 400, typed('oauth_state_invalid', EXPIRED));
  expect(await screen.findByText(EXPIRED)).toBeInTheDocument();
});

it("keeps the service's words for a refusal without a code of its own", async () => {
  await refused('zh-CN', 'github', 503, { detail: 'GitHub App is not configured' });
  expect(await screen.findByText('GitHub App is not configured')).toBeInTheDocument();
});
