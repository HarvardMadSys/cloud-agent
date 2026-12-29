'use client';

import { DeploymentDate, DeploymentVersion, SiteLinks } from '@/components/DeploymentDetails';
import { FooterCredit } from '@/components/ProjectCredit';
import { useT } from '@/components/providers/LocaleProvider';

const LINK_CLASS = 'hover:underline focus-visible:underline';

/**
 * The last thing on a public page (the home page, sign-in, Terms, Team), after
 * its content and scrolling with it. The app's own pages pin nothing to the
 * window's edge: About in the account menu shows the same facts there.
 */
export function DeploymentFooter() {
  const t = useT();
  return (
    <footer className="flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-0.5 border-t border-border bg-surface-muted px-3 pb-[calc(0.25rem+var(--ui-safe-bottom))] pt-1 text-[12px] text-muted">
      <FooterCredit linkClassName={LINK_CLASS} />
      <SiteLinks linkClassName={LINK_CLASS} />
      <span>
        {t('deployment.version')}: <DeploymentVersion />
      </span>
      <span>
        {t('deployment.date')}: <DeploymentDate />
      </span>
    </footer>
  );
}
