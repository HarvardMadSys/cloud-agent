// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { listSshServers } from '@/lib/api/sshServers';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';
import { SshServersSection } from './SshServersSection';

// A failed read on a Chinese page: the client's own words for it are Chinese,
// and one with no words at all still says the section's own sentence.

vi.mock('@/lib/api/sshServers', () => ({
  listSshServers: vi.fn(),
  createSshServer: vi.fn(),
  updateSshServer: vi.fn(),
  scanSshServer: vi.fn(),
  verifySshServer: vi.fn(),
  rotateSshServerKey: vi.fn(),
  deleteSshServer: vi.fn(),
}));

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

beforeEach(() => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  localStorage.clear();
});

it.each<[string, unknown, string]>([
  [
    'a 429 page that is not JSON',
    new APIError('RATE_LIMIT_EXCEEDED', 'HTTP 429', 429),
    '请求过于频繁，请稍后再试。',
  ],
  [
    'a request that got no answer',
    new APIError('NETWORK_ERROR', 'Failed to fetch'),
    '网络错误，请检查网络连接。',
  ],
  // getErrorMessage has only its generic sentence for these, which the section
  // compares with ERROR_MESSAGES to say its own instead.
  ['a failure with no words', 'offline', '无法加载 SSH 服务器。'],
  [
    'an error with an empty message',
    new APIError('UNKNOWN_ERROR', '', 500),
    '无法加载 SSH 服务器。',
  ],
])('says a failed read in Chinese: %s', async (_, cause, said) => {
  vi.mocked(listSshServers).mockRejectedValue(cause);
  render(
    <LocaleProvider>
      <SshServersSection />
    </LocaleProvider>,
  );
  expect(await screen.findByRole('alert')).toHaveTextContent(said);
});
