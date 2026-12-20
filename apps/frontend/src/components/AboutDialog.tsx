'use client';

// About, from the account menu: what the public pages' footer shows, for the
// app's own pages, which keep the window's full height for the work instead of
// a strip of credits and build details along its bottom edge.

import { useId, useRef, type RefObject } from 'react';
import { createPortal } from 'react-dom';
import { DeploymentDate, DeploymentVersion, SiteLinks } from '@/components/DeploymentDetails';
import { FooterCredit } from '@/components/ProjectCredit';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useModalDialog } from '@/components/ui/useModalDialog';

const LINK = 'ui-focus-ring rounded-sm text-accent hover:underline';

function AboutPanel({
  onClose,
  returnFocus,
}: {
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement>;
}) {
  const t = useT();
  const { branding } = useSiteConfig();
  const panel = useRef<HTMLDivElement>(null);
  const titleId = useId();
  useModalDialog(panel, { onClose, initialFocus: 'button[data-close]', returnFocus });
  return createPortal(
    <div className="fixed inset-0 z-[60] flex items-center justify-center p-4">
      <button
        type="button"
        tabIndex={-1}
        aria-label={t('about.close')}
        onClick={onClose}
        className="absolute inset-0 cursor-default bg-gray-900/25 dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="ui-card relative max-h-full w-full max-w-sm overflow-y-auto p-5"
      >
        <h2 id={titleId} className="text-base font-semibold text-foreground">
          {t('about.title', { app_name: branding.appName })}
        </h2>
        <p className="mt-1 text-sm text-muted">
          <FooterCredit linkClassName={LINK} />
        </p>
        <dl className="mt-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
          <dt className="text-muted">{t('deployment.version')}</dt>
          <dd className="text-foreground">
            <DeploymentVersion />
          </dd>
          <dt className="text-muted">{t('deployment.date')}</dt>
          <dd className="text-foreground">
            <DeploymentDate />
          </dd>
        </dl>
        <p className="mt-4 flex flex-wrap gap-x-4 gap-y-1 text-sm">
          <SiteLinks linkClassName={LINK} onNavigate={onClose} />
        </p>
        <div className="mt-5 flex justify-end">
          <button
            type="button"
            data-close
            onClick={onClose}
            className="ui-button ui-button-primary min-h-11"
          >
            {t('about.close')}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

/**
 * The deployment's credit, release and date, with Terms, and Team and the
 * source when the deployment declares them. Closing it gives focus back to
 * `returnFocus`, the control that opened it.
 */
export function AboutDialog({
  open,
  onClose,
  returnFocus,
}: {
  open: boolean;
  onClose: () => void;
  returnFocus?: RefObject<HTMLElement>;
}) {
  return open ? <AboutPanel onClose={onClose} returnFocus={returnFocus} /> : null;
}
