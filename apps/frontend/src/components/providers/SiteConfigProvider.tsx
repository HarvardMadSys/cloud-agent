'use client';

// Deployment identity, resolved on the server per request (`config/site.server.ts`). The default is
// neutral, so a component outside the provider never shows a deployment's brand.

import { createContext, useContext } from 'react';

import { NEUTRAL_SITE_CONFIG, type RuntimeSiteConfig } from '@/config/site';

const SiteConfigContext = createContext<RuntimeSiteConfig>(NEUTRAL_SITE_CONFIG);

export function SiteConfigProvider({
  config,
  children,
}: {
  config: RuntimeSiteConfig;
  children: React.ReactNode;
}) {
  return <SiteConfigContext.Provider value={config}>{children}</SiteConfigContext.Provider>;
}

export function useSiteConfig(): RuntimeSiteConfig {
  return useContext(SiteConfigContext);
}
