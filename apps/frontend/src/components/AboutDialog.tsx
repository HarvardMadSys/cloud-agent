'use client';

// About, from the account menu: what the public pages' footer shows, for the
// app's own pages, which keep the window's full height for the work instead of
// a strip of credits and build details along its bottom edge.

import {
  createContext,
  useContext,
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type ReactNode,
  type RefObject,
} from 'react';
import { createPortal } from 'react-dom';
import { DeploymentDate, DeploymentVersion, SiteLinks } from '@/components/DeploymentDetails';
import { FooterCredit } from '@/components/ProjectCredit';
import { useT } from '@/components/providers/LocaleProvider';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { ExitGhost } from '@/lib/exitGhost';

const LINK = 'ui-focus-ring rounded-sm ui-link';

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
        className="ui-scrim absolute inset-0 cursor-default bg-gray-900/25 dark:bg-black/50"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="ui-dialog-panel ui-card relative max-h-full w-full max-w-sm overflow-y-auto p-5"
      >
        <h2 id={titleId} className="text-base font-semibold text-foreground">
          {t('about.title', { app_name: branding.appName })}
        </h2>
        <p className="mt-1 text-sm text-secondary">
          <FooterCredit linkClassName={LINK} />
        </p>
        <dl className="mt-4 grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5 text-sm">
          {/* Who runs this deployment, as Admin names it (`site.org_name`): the
              credit above is for the code, whoever runs it. */}
          {branding.orgName ? (
            <>
              <dt className="text-secondary">{t('about.operatedBy')}</dt>
              <dd className="min-w-0 break-words text-foreground">
                {branding.orgUrl ? (
                  <a
                    href={branding.orgUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className={LINK}
                  >
                    {branding.orgName}
                  </a>
                ) : (
                  branding.orgName
                )}
              </dd>
            </>
          ) : null}
          <dt className="text-secondary">{t('deployment.version')}</dt>
          <dd className="text-foreground">
            <DeploymentVersion />
          </dd>
          <dt className="text-secondary">{t('deployment.date')}</dt>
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
      <ExitGhost />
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

type About = {
  open: () => void;
  /** Adds an account menu's button to those About can give focus back to. */
  register: (trigger: RefObject<HTMLElement>) => () => void;
};

const AboutContext = createContext<About | null>(null);

/**
 * The app shell's one About. It is held above the task list and the header,
 * so it stays open when the account menu that opened it unmounts: the task
 * list folds when a run's sandbox starts, and on a phone's width it is a
 * drawer that closes. Its clicks do not pass through the task list either,
 * whose link handler closes that drawer. Closing About gives focus to
 * whichever account menu button is on the page by then.
 */
export function AboutProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const triggers = useRef(new Set<RefObject<HTMLElement>>());
  const about = useMemo<About>(
    () => ({
      open: () => setOpen(true),
      register: (trigger) => {
        triggers.current.add(trigger);
        return () => {
          triggers.current.delete(trigger);
        };
      },
    }),
    [],
  );
  const returnFocus = useMemo<RefObject<HTMLElement>>(
    () => ({
      get current() {
        for (const trigger of triggers.current)
          if (trigger.current?.isConnected) return trigger.current;
        return null;
      },
    }),
    [],
  );
  return (
    <AboutContext.Provider value={about}>
      {children}
      <AboutDialog open={open} onClose={() => setOpen(false)} returnFocus={returnFocus} />
    </AboutContext.Provider>
  );
}

/**
 * Opens the shell's About. While `trigger` is on the page, closing About gives
 * focus back to it. Must be inside an {@link AboutProvider}.
 */
export function useOpenAbout(trigger: RefObject<HTMLElement>): () => void {
  const about = useContext(AboutContext);
  if (!about) throw new Error('useOpenAbout needs an AboutProvider');
  const { register } = about;
  useEffect(() => register(trigger), [register, trigger]);
  return about.open;
}
