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
import { DialogCloseButton } from '@/components/ui/DialogCloseButton';
import { useModalDialog } from '@/components/ui/useModalDialog';
import { ExitGhost } from '@/lib/exitGhost';
import { Fact, Facts } from '@/components/ui/Facts';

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
        className="ui-scrim absolute inset-0 cursor-default"
      />
      <div
        ref={panel}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="ui-dialog-panel ui-card relative max-h-full w-full max-w-sm overflow-y-auto p-5"
      >
        <div className="flex items-center justify-between gap-4">
          <h2 id={titleId} className="min-w-0 text-base font-semibold text-foreground">
            {t('about.title', { app_name: branding.appName })}
          </h2>
          <DialogCloseButton label={t('about.close')} data-close onClick={onClose} />
        </div>
        <p className="mt-1 text-sm text-secondary">
          <FooterCredit linkClassName={LINK} />
        </p>
        <Facts look="plain" className="mt-4">
          {/* Who runs this deployment, as Admin names it (`site.org_name`): the
              credit above is for the code, whoever runs it. */}
          {branding.orgName ? (
            <Fact label={t('about.operatedBy')}>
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
