// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as client from '@/lib/api/client';
import type { ModelSignInOffer } from '@/lib/api/modelConnections';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import { ModelSignInButton } from './ModelSignInButton';

// The Models page's sign-in button on a Chinese page: a refusal whose code has
// one sentence is said in Chinese, through the real request.

vi.mock('../agents/githubAccess', () => ({ leaveFor: vi.fn() }));

beforeAll(async () => {
  await loadDictionary('zh-CN');
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  localStorage.clear();
});

const trip: ModelSignInOffer = { name: 'Example Inference', base_url: 'https://api.example/v1' };

it.each([
  [
    trip,
    '创建或关联 Example Inference 账号',
    429,
    'model_sign_in_rate_limited',
    'You started signing in too many times in the last hour. Try again later, or add the connection by hand.',
    '过去一小时内你发起登录的次数过多。请稍后再试，或手动添加连接。',
  ],
  [
    { ...trip, creates_account: true },
    '设置模型',
    409,
    'model_sign_in_in_progress',
    'Your models are already being set up. Refresh the page in a minute.',
    '你的模型正在设置中。请一分钟后刷新页面。',
  ],
])('says a refusal in Chinese: %#', async (offer, button, status, type, message, said) => {
  localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    Response.json({ detail: { error: { type, message } } }, { status }),
  );
  render(
    <LocaleProvider>
      <ModelSignInButton offer={offer} />
    </LocaleProvider>,
  );

  fireEvent.click(await screen.findByRole('button', { name: button }));

  expect(await screen.findByRole('alert')).toHaveTextContent(said);
  expect(screen.getByRole('alert')).not.toHaveTextContent(message);
});
