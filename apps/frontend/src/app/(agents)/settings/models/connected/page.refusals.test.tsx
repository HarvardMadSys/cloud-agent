// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, beforeAll, beforeEach, expect, it, vi } from 'vitest';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import * as client from '@/lib/api/client';
import { LOCALE_STORAGE_KEY, type Locale } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import ModelSignInCallbackPage from './page';

// Where the model provider sends the owner back: a refusal whose code has one
// sentence is said in the reader's language, through the real request.

const navigation = vi.hoisted(() => ({ replace: vi.fn() }));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams('state=signed-state&code=one-time-code'),
}));

const EXPIRED = 'This sign-in expired or was already used. Start again from the Models page.';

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

async function refusedWith(locale: Locale, status: number, type: string, message: string) {
  localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  vi.spyOn(client, 'fetchWithAuth').mockResolvedValue(
    Response.json({ detail: { error: { type, message } } }, { status }),
  );
  render(
    <LocaleProvider>
      <ModelSignInCallbackPage />
    </LocaleProvider>,
  );
  return screen.findByRole('alert');
}

it('says an expired sign-in in Chinese', async () => {
  const alert = await refusedWith('zh-CN', 400, 'model_sign_in_expired', EXPIRED);
  expect(alert).toHaveTextContent('此次登录已过期或已被使用。请回到模型页面重新开始。');
  expect(navigation.replace).not.toHaveBeenCalled();
});

it('says it in English on an English page', async () => {
  const alert = await refusedWith('en', 400, 'model_sign_in_expired', EXPIRED);
  expect(alert).toHaveTextContent(EXPIRED);
});

it("keeps the service's words where they name the provider", async () => {
  const message =
    'Example Inference did not accept this sign-in, so no key was issued. Start again.';
  const alert = await refusedWith('zh-CN', 400, 'model_sign_in_refused', message);
  expect(alert).toHaveTextContent(message);
});
