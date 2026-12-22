'use client';

import { useEffect, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useReconnecting } from '@/lib/api/serverReach';

import { onAgentRecordsChanged } from './agentPush';

/** Checks are at least this far apart, and the first comes this long after the page loads. */
export const DEPLOYMENT_CHECK_GAP_MS = 60_000;

/** The deployment the web server runs now (`app/deployment/route.ts`), or '' when unknown. */
async function servedVersion(): Promise<string> {
  try {
    const response = await fetch('/deployment', { cache: 'no-store' });
    if (!response.ok) return '';
    const body = (await response.json()) as { version?: unknown } | null;
    return typeof body?.version === 'string' ? body.version : '';
  } catch {
    return '';
  }
}

/**
 * Whether the web server now runs another deployment than the one that rendered this page. Asked
 * when the page could have missed a deployment (tab shown, window focused, back online, change
 * stream reconnected), never on a timer.
 */
function useNewerDeployment(): boolean {
  const { deployment } = useSiteConfig();
  // The version this page's code came with: a later render of the layout can carry the new server's
  // version while the code stays the old one.
  const [rendered] = useState(() => deployment?.version ?? '');
  const [newer, setNewer] = useState(false);
  const lastCheck = useRef(0);

  useEffect(() => {
    if (!rendered || newer) return undefined;
    let stopped = false;
    // The page was current when it was rendered.
    lastCheck.current = Date.now();
    const check = () => {
      if (Date.now() - lastCheck.current < DEPLOYMENT_CHECK_GAP_MS) return;
      lastCheck.current = Date.now();
      void servedVersion().then((served) => {
        if (!stopped && served && served !== rendered) setNewer(true);
      });
    };
    const onVisibility = () => {
      if (document.visibilityState === 'visible') check();
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('focus', check);
    window.addEventListener('online', check);
    const unlisten = onAgentRecordsChanged((change) => {
      if (change.resync) check();
    });
    return () => {
      stopped = true;
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('focus', check);
      window.removeEventListener('online', check);
      unlisten();
    };
  }, [rendered, newer]);

  return newer;
}

/**
 * Offers a reload once the server runs a newer deployment, and waits while the shell says it is
 * reconnecting.
 */
export function NewVersionNotice() {
  const t = useT();
  const newer = useNewerDeployment();
  const reconnecting = useReconnecting();
  const [closed, setClosed] = useState(false);
  if (!newer || closed || reconnecting) return null;
  return (
    <div
      role="status"
      className="flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-1 border-b border-border bg-surface px-3 py-1 text-xs text-foreground"
    >
      <span>{t('deployment.newVersion')}</span>
      <button
        type="button"
        onClick={() => window.location.reload()}
        className="ui-focus-ring rounded-md px-1.5 py-0.5 font-medium ui-link [@media(pointer:coarse)]:min-h-11"
      >
        {t('deployment.reload')}
      </button>
      <button
        type="button"
        onClick={() => setClosed(true)}
        className="ui-focus-ring rounded-md px-1.5 py-0.5 text-secondary hover:text-foreground [@media(pointer:coarse)]:min-h-11"
      >
        {t('deployment.notNow')}
      </button>
    </div>
  );
}
