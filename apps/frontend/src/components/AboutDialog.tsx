'use client';

// About, from the account menu: what the public pages' footer shows, for the
// app's own pages, which keep the window's full height for the work instead of
// a strip of credits and build details along its bottom edge.

import type { RefObject } from 'react';
import { DeploymentDate, DeploymentVersion, SiteLinks } from '@/components/DeploymentDetails';
import { FooterCredit } from '@/components/ProjectCredit';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { DialogFrame } from '@/components/ui/DialogFrame';
import { Fact, Facts } from '@/components/ui/Facts';

const LINK = 'ui-focus-ring rounded-sm ui-link';

export interface AboutDialogProps {
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement>;
}

/**
 * The deployment's credit, release and date, with Terms, and Team and the
 * source when the deployment declares them. Closing it gives focus back to
 * `returnFocus`, the control that opened it.
 */
export function AboutDialog({ onClose, returnFocus }: AboutDialogProps) {
  const t = useT();
  const { branding } = useSiteConfig();
  return (
    <DialogFrame
      size="sm"
      title={t('about.title', { app_name: branding.appName })}
      description={<FooterCredit linkClassName={LINK} />}
      closeLabel={t('about.close')}
      onClose={onClose}
      returnFocus={returnFocus}
    >
      <Facts look="plain">
        {/* Who runs this deployment, as Admin names it (`site.org_name`): the
            credit above is for the code, whoever runs it. */}
        {branding.orgName ? (
          <Fact label={t('about.operatedBy')}>
            {branding.orgUrl ? (
              <a href={branding.orgUrl} target="_blank" rel="noopener noreferrer" className={LINK}>
                {branding.orgName}
              </a>
            ) : (
              branding.orgName
            )}
          </Fact>
        ) : null}
        <Fact label={t('deployment.version')}>
          <DeploymentVersion />
        </Fact>
        <Fact label={t('deployment.date')}>
          <DeploymentDate />
        </Fact>
      </Facts>
      <p className="mt-4 flex flex-wrap gap-x-4 gap-y-1 text-sm">
        <SiteLinks linkClassName={LINK} onNavigate={onClose} />
      </p>
    </DialogFrame>
  );
}
