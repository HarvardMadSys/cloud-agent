import { renderToString } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { signedOutPage } from '@/test/signedOutPage';

vi.mock('server-only', () => ({}));
vi.mock('next/navigation', () => ({
  usePathname: () => '/',
  useRouter: () => ({}),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/config/auth.server', () => ({
  readRuntimeAuthConfig: async () => ({
    signup_enabled: true,
    sign_in_provider: { name: 'Example' },
  }),
}));

// The pages outside the app that say something before the session is read.
it.each([
  'account',
  'accounts',
  'forgot-password',
  'login',
  'resend-verification',
  'reset-password',
  'setup',
  'setup/administrator',
  'sign-in/provider',
  'signup',
  'team',
  'teams/join',
  'terms',
  'verify-email',
])('/%s is sent with every string that its first drawing says', async (path) => {
  const { page, lacks } = await signedOutPage(path);
  const html = renderToString(page);
  expect([...lacks]).toEqual([]);
  expect(html).toMatch(/[\u4e00-\u9fff]/);
});
