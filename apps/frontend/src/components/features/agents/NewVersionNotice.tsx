'use client';

import { useEffect, useRef, useState } from 'react';

import { useT } from '@/components/providers';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useReconnecting } from '@/lib/api/serverReach';
import { setPageIsEarlier } from '@/lib/earlierRelease';

import { onAgentRecordsChanged } from './pushedRecords';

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

/** Whether the event is a script or style of the app that could not be loaded. */
function partFailed({ target }: Event): boolean {
  const address =
    target instanceof HTMLScriptElement
      ? target.src
      : target instanceof HTMLLinkElement
        ? target.href
        : '';
  return address.includes('/_next/static/');
}

/**
 * `newer` once the web server runs another deployment than the one that rendered this page, and
 * `needed` once a part of the page could not be loaded besides. Asked when the page could have
 * missed a deployment (tab shown, window focused, back online, change stream reconnected) and when
 * a part fails, never on a timer.
 */
function useNewerDeployment(): 'newer' | 'needed' | null {
  const { deployment } = useSiteConfig();
  // The version this page's code came with: a later render of the layout can carry the new server's
  // version while the code stays the old one.
  const [rendered] = useState(() => deployment?.version ?? '');
  const [found, setFound] = useState<'newer' | 'needed' | null>(null);
  const lastCheck = useRef(0);
  const failed = useRef(false);

  useEffect(() => {
    if (!rendered || found === 'needed') return undefined;
    let stopped = false;
    let asking = false;
    const tell = () => {
      setFound(failed.current ? 'needed' : 'newer');
      if (failed.current) setPageIsEarlier();
    };
    // The page was current when it was rendered.
    lastCheck.current ||= Date.now();
    const ask = async () => {
      if (asking) return;
      asking = true;
      lastCheck.current = Date.now();
      const served = await servedVersion();
      asking = false;
      if (stopped) return;
      if (served && served !== rendered) tell();
      // The same release, or no answer: the connection failed, and trying again may help.
      else failed.current = false;
    };
    const check = () => {
      if (!found && Date.now() - lastCheck.current >= DEPLOYMENT_CHECK_GAP_MS) void ask();
    };
    const onError = (event: Event) => {
      if (!partFailed(event)) return;
      failed.current = true;
      // Also when a newer release is known: without an answer it is the connection that failed.
      void ask();
    };
    const onVisibility = () => {
      if (document.visibilityState === 'visible') check();
    };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('focus', check);
    window.addEventListener('online', check);
    // Such an event does not bubble.
    window.addEventListener('error', onError, true);
    const unlisten = onAgentRecordsChanged((change) => {
      if (change.resync) check();
    });
    return () => {
      stopped = true;
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('focus', check);
      window.removeEventListener('online', check);
      window.removeEventListener('error', onError, true);
      unlisten();
    };
  }, [rendered, found]);

  return found;
}

/**
 * Offers a reload once the server runs a newer deployment, and waits while the shell says it is
 * reconnecting. Closed with Not now, it comes back when a part of the page needs the reload.
 */
export function NewVersionNotice() {
  const t = useT();
  const found = useNewerDeployment();
  const reconnecting = useReconnecting();
  const [closed, setClosed] = useState<typeof found>(null);
  if (!found || closed === found || reconnecting) return null;
  return (
    <div
      role="status"
      className="flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-1 border-b border-border bg-surface px-3 py-1 text-xs text-foreground"
    >
      <span>{t(found === 'needed' ? 'deployment.earlier' : 'deployment.newVersion')}</span>
      <button
        type="button"
        onClick={() => window.location.reload()}
        className="ui-focus-ring rounded-md px-1.5 py-0.5 font-medium ui-link [@media(pointer:coarse)]:min-h-11"
      >
        {t('deployment.reload')}
      </button>
      <button
        type="button"
        onClick={() => setClosed(found)}
        className="ui-focus-ring rounded-md px-1.5 py-0.5 text-secondary hover:text-foreground [@media(pointer:coarse)]:min-h-11"
      >
        {t('deployment.notNow')}
      </button>
    </div>
  );
}
