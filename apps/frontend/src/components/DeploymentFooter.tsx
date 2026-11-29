'use client';

import Link from 'next/link';
import { useSiteConfig } from '@/components/providers/SiteConfigProvider';
import { useT } from '@/components/providers/LocaleProvider';

const LINK_CLASS = 'hover:underline focus-visible:underline';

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

export function DeploymentFooter({ className = '' }: { className?: string }) {
  const { deployment, content } = useSiteConfig();
  const t = useT();
  const version = deployment?.version ?? '';
  const shortVersion = /^[a-f\d]{40}$/i.test(version) ? version.slice(0, 7) : version;
  const deployedAt = deployment?.deployedAt;
  const deployedDate = deployedAt ? easternDate.format(new Date(deployedAt)) : null;
  const deployedTimeEastern = deployedAt ? easternTime.format(new Date(deployedAt)) : null;

  return (
    <footer
      className={`flex shrink-0 flex-wrap items-center justify-center gap-x-3 gap-y-0.5 border-t border-border bg-surface-muted px-3 py-1 text-[11px] text-muted ${className}`}
    >
      <a
        href="https://seas.harvard.edu/"
        target="_blank"
        rel="noopener noreferrer"
        className="hover:underline focus-visible:underline"
      >
        Harvard SEAS
      </a>
      <a
        href="https://madsys.seas.harvard.edu/"
        target="_blank"
        rel="noopener noreferrer"
        className="hover:underline focus-visible:underline"
      >
        MadSys Group
      </a>
      <Link href="/terms" className={LINK_CLASS}>
        {t('footer.terms')}
      </Link>
      {/* The deployment's own site files declare these; none hides them. */}
      {content?.team.length ? (
        <Link href="/team" className={LINK_CLASS}>
          {t('footer.team')}
        </Link>
      ) : null}
      {content?.sourceUrl ? (
        <a
          href={content.sourceUrl}
          target="_blank"
          rel="noopener noreferrer"
          className={LINK_CLASS}
        >
          GitHub
        </a>
      ) : null}
      <span>
        {t('deployment.version')}:{' '}
        <span title={version || undefined}>{shortVersion || t('deployment.unavailable')}</span>
      </span>
      <span>
        {t('deployment.date')}:{' '}
        {deployedAt ? (
          <time dateTime={deployedAt} title={deployedAt}>
            {deployedDate} · {deployedTimeEastern}
          </time>
        ) : (
          t('deployment.unavailable')
        )}
      </span>
    </footer>
  );
}
