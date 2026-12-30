// @vitest-environment jsdom
// What a signed-out page says once its reads are over, while the file with its language is still on
// its way. `signedOutPages.server.test.tsx` has the first drawing.
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { phoneAuthOptions } from '@/test/accounts';
import { signedOutPage } from '@/test/signedOutPage';

vi.mock('server-only', () => ({}));
vi.mock('@/lib/i18n/dictionaries/zh-CN-core', () => new Promise(() => {}));
vi.mock('next/navigation', () => ({
  usePathname: () => '/',
  useRouter: () => ({}),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/config/auth.server', () => ({ readRuntimeAuthConfig: async () => null }));

const OPTIONS = phoneAuthOptions({
  email_code: true,
  provider_signup_enabled: true,
  sign_in_provider: { name: 'Example' },
  terms_text: 'Last updated: May 1, 2026.\n\n1. About. These are the terms.',
});
const ACCOUNT = { id: 'a', label: 'a@example.edu', active: true, agent_access: { allowed: true } };
const ANSWERS = {
  options: OPTIONS,
  config: OPTIONS,
  accounts: { accounts: [ACCOUNT, { ...ACCOUNT, id: 'b', active: false }], max_accounts: 2 },
} as const;

/** The reads that fail. */
let failing: string[] = [];
beforeEach(() => {
  failing = [];
  window.localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
  vi.stubGlobal('fetch', async (asked: RequestInfo | URL) => {
    const name = new URL(String(asked), 'http://app').pathname.split('/').pop()!;
    if (failing.includes(name) || !Object.hasOwn(ANSWERS, name))
      return new Response('{}', { status: 503 });
    return Response.json(ANSWERS[name as keyof typeof ANSWERS]);
  });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  window.localStorage.clear();
});

async function open(path: string): Promise<Set<string>> {
  const { page, lacks } = await signedOutPage(path);
  render(page);
  return lacks;
}

it.each([
  ['accounts', '本浏览器已登录的账号数已达上限（2）。请先退出一个。'],
  ['forgot-password', '邮箱'],
  ['login', '还没有账号？'],
  ['resend-verification', '邮箱'],
  ['sign-in/provider', '无法登录'],
  ['signup', '登录资料'],
  ['terms', '法律条款'],
])('/%s is sent with every string that it says once its reads have come', async (path, said) => {
  const lacks = await open(path);
  expect((await screen.findAllByText(said)).length).toBeGreaterThan(0);
  expect([...lacks]).toEqual([]);
});

it('/signup is sent with what its Terms dialog says, agreed to or not', async () => {
  const lacks = await open('signup');
  fireEvent.click(await screen.findByRole('button', { name: '不同意' }));
  expect(await screen.findByText(/不同意则无法创建账号/)).toBeInTheDocument();
  expect([...lacks]).toEqual([]);
});

it.each([
  ['accounts', 'config', '重试'],
  ['accounts', 'accounts', '添加其他账号'],
  ['login', 'config', '重试'],
  ['signup', 'options', '注册页面加载失败。'],
  ['terms', 'options', '服务条款加载失败。'],
])('/%s is sent with what it says when its read of %s fails', async (path, read, said) => {
  failing = [read];
  const lacks = await open(path);
  expect((await screen.findAllByText(said)).length).toBeGreaterThan(0);
  expect([...lacks]).toEqual([]);
});
