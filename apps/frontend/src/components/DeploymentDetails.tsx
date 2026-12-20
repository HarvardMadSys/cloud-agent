'use client';

// What a deployment says about itself: the release it runs, when it went live,
// and the pages its site files declare. The public pages' footer and About in
// the account menu show the same facts, so they render them from here.

import Link from 'next/link';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useT } from '@/components/providers/LocaleProvider';

// Eastern time (America/New_York) so the shown time tracks daylight saving (EST/EDT).
// The date is taken in the same zone: a UTC date beside an Eastern time names the
// wrong day for every deployment between 7 PM (8 PM in summer) and midnight Eastern.
// en-CA writes the date as YYYY-MM-DD.
const easternDate = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
});

const easternTime = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  hour: 'numeric',
  minute: '2-digit',
  timeZoneName: 'short',
});

/** The release's first seven characters, with the full commit in its tooltip. */
export function DeploymentVersion() {
  const { deployment } = useSiteConfig();
  const t = useT();
  const version = deployment?.version ?? '';
  const shortVersion = /^[a-f\d]{40}$/i.test(version) ? version.slice(0, 7) : version;
  return <span title={version || undefined}>{shortVersion || t('deployment.unavailable')}</span>;
}

/** When the deployment went live, in US Eastern time, or that it is not known. */
export function DeploymentDate() {
  const { deployment } = useSiteConfig();
  const t = useT();
  const deployedAt = deployment?.deployedAt;
  if (!deployedAt) return <>{t('deployment.unavailable')}</>;
  const date = new Date(deployedAt);
  return (
    <time dateTime={deployedAt} title={deployedAt}>
      {easternDate.format(date)} · {easternTime.format(date)}
    </time>
  );
}

/**
 * Terms, and the Team page and the source when the deployment's own site files
 * declare them; none hides them. `onNavigate` runs when Terms or Team is
 * followed, before the page changes.
 */
export function SiteLinks({
  linkClassName,
  onNavigate,
}: {
  linkClassName: string;
  onNavigate?: () => void;
}) {
  const { content } = useSiteConfig();
  const t = useT();
  return (
    <>
      <Link href="/terms" className={linkClassName} onClick={onNavigate}>
        {t('footer.terms')}
      </Link>
      {content?.team.length ? (
        <Link href="/team" className={linkClassName} onClick={onNavigate}>
          {t('footer.team')}
        </Link>
      ) : null}
      {content?.sourceUrl ? (
        <a
          href={content.sourceUrl}
          target="_blank"
          rel="noopener noreferrer"
          className={linkClassName}
        >
          GitHub
        </a>
      ) : null}
    </>
  );
}
