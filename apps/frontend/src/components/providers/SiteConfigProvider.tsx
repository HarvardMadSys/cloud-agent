'use client';

// Deployment identity, resolved on the server per request (`config/site.server.ts`). The default is
// neutral, so a component outside the provider never shows a deployment's brand.

import { createContext, useCallback, useContext, useRef, useState } from 'react';

import { NEUTRAL_SITE_CONFIG } from '@/config/neutralSite';
import type { RuntimeSiteConfig } from '@/config/site';

const SiteConfigContext = createContext<RuntimeSiteConfig>(NEUTRAL_SITE_CONFIG);
const ReadAgainContext = createContext(async () => {});

export function SiteConfigProvider({
  config,
  children,
}: {
  config: RuntimeSiteConfig;
  children: React.ReactNode;
}) {
  // What was read again, and over which `config`: one that the server has rendered since is newer.
  const [saved, setSaved] = useState<Record<'read' | 'over', RuntimeSiteConfig>>();
  const latest = useRef(config);
  latest.current = config;
  const readAgain = useCallback(async () => {
    const { readAppearance } = await import('@/lib/api/siteAppearance');
    const appearance = await readAppearance();
    const over = latest.current;
    if (appearance) setSaved({ read: { ...appearance, deployment: over.deployment }, over });
  }, []);
  return (
    <SiteConfigContext.Provider value={saved?.over === config ? saved.read : config}>
      <ReadAgainContext.Provider value={readAgain}>{children}</ReadAgainContext.Provider>
    </SiteConfigContext.Provider>
  );
}

export function useSiteConfig(): RuntimeSiteConfig {
  return useContext(SiteConfigContext);
}

/** Reads the names and links of the site again after they were changed, for the whole app. */
export function useReadSiteAgain(): () => Promise<void> {
  return useContext(ReadAgainContext);
}
