import { join } from 'node:path';
import { renderToString } from 'react-dom/server';
import { expect, it, vi } from 'vitest';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { signedOutStrings } from '@/lib/i18n/signedOutStrings.server';
import type { Dictionary } from '@/lib/i18n/translate';
import { Providers } from './Providers';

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
  'setup/administrator',
  'sign-in/provider',
  'signup',
  'team',
  'teams/join',
  'terms',
  'verify-email',
])('/%s is sent with every string that its first drawing says', async (path) => {
  const { default: Page } = await import(join(__dirname, path, 'page.tsx'));
  const page = Page.constructor.name === 'AsyncFunction' ? await Page() : <Page />;
  const lacks = new Set<string>();
  const strings = new Proxy(signedOutStrings('zh-CN')!, {
    get(sent, key: keyof Dictionary) {
      if (!sent[key]) lacks.add(key);
      return sent[key];
    },
  });
  const html = renderToString(
    <Providers
      siteConfig={NEUTRAL_SITE_CONFIG}
      sessionCookie={false}
      locale="zh-CN"
      strings={strings}
    >
      {page}
    </Providers>,
  );
  expect([...lacks]).toEqual([]);
  expect(html).toMatch(/[\u4e00-\u9fff]/);
});
