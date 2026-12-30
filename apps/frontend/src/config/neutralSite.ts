// Every page has this one. In `site.ts` it would bring the parser there with it.

import type { RuntimeSiteConfig } from './site';

/** Also the context's default, so it is generic: a fallback never names a real site. */
export const NEUTRAL_SITE_CONFIG: RuntimeSiteConfig = {
  branding: {
    appName: 'Cloud Agent',
    orgName: '',
    orgUrl: '',
    statusUrl: '',
    docsUrl: '',
    contactUrl: '',
  },
};
