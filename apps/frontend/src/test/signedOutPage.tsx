import { join } from 'node:path';
import { Providers } from '@/app/Providers';
import { NEUTRAL_SITE_CONFIG } from '@/config/site';
import { signedOutStrings } from '@/lib/i18n/signedOutStrings.server';
import type { Dictionary } from '@/lib/i18n/translate';

/**
 * A page outside the app as the server gives it to a signed-out reader of Chinese, and the strings
 * it has asked for that were not sent.
 */
export async function signedOutPage(path: string) {
  const { default: Page } = await import(join(process.cwd(), 'src/app', path, 'page.tsx'));
  const lacks = new Set<string>();
  const strings = new Proxy(signedOutStrings('zh-CN')!, {
    get(sent, key: keyof Dictionary) {
      if (!sent[key]) lacks.add(key);
      return sent[key];
    },
  });
  const page = (
    <Providers
      siteConfig={NEUTRAL_SITE_CONFIG}
      sessionCookie={false}
      locale="zh-CN"
      strings={strings}
    >
      {Page.constructor.name === 'AsyncFunction' ? await Page() : <Page />}
    </Providers>
  );
  return { page, lacks };
}
