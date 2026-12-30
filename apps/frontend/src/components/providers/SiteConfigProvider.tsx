'use client';

// Deployment identity, resolved on the server per request (`config/site.server.ts`). The default is
// neutral, so a component outside the provider never shows a deployment's brand.

import { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';

import { NEUTRAL_SITE_CONFIG, type PublicAppearance, type RuntimeSiteConfig } from '@/config/site';

const SiteConfigContext = createContext<RuntimeSiteConfig>(NEUTRAL_SITE_CONFIG);
const ReadAgainContext = createContext(async () => {});

export function SiteConfigProvider({
  config,
  children,
}: {
  config: RuntimeSiteConfig;
  children: React.ReactNode;
}) {
  const [saved, setSaved] = useState<PublicAppearance | null>(null);
  const reads = useRef(0);
  const readAgain = useCallback(async () => {
    const mine = (reads.current += 1);
    const { readAppearance } = await import('@/lib/api/siteAppearance');
    const appearance = await readAppearance();
    if (appearance && mine === reads.current) setSaved(appearance);
  }, []);
  const shown = useMemo(
    () => (saved ? { ...saved, deployment: config.deployment } : config),
    [config, saved],
  );
  return (
    <SiteConfigContext.Provider value={shown}>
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
