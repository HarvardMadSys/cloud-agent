'use client';

import type { ReactNode } from 'react';
import { useT } from '@/components/providers/LocaleProvider';
import type { TranslationKey } from '@/lib/i18n/translate';
import { SupporterLogo } from './SupporterLogos';

/** The page's column: every section starts and ends on the same two edges. */
export const COLUMN = 'mx-auto w-full max-w-[1120px] px-5 sm:px-8';

// Proper nouns, as the app's own model connection pages spell them, in every language.
const AGENTS = [
  'Claude Code',
  'Codex',
  'pi',
  'OpenCode',
  'Kilo Code',
  'Grok Build',
  'Muse Code',
  'Antigravity',
];

// The course whose teaching the agentability portrait draws on.
const COURSE_URL = 'https://cs2680.com';

function Claim({
  id,
  lead,
  tail,
  children,
}: {
  id: string;
  lead: TranslationKey;
  tail: TranslationKey;
  children: ReactNode;
}) {
  const t = useT();
  return (
    <section
      aria-labelledby={id}
      className="grid gap-x-12 gap-y-4 border-t border-border py-10 md:grid-cols-[minmax(0,5fr)_minmax(0,6fr)] md:py-14"
    >
      <h2
        id={id}
        className="break-keep font-title text-[clamp(29px,3.4vw,38px)] font-semibold leading-[1.1] tracking-[-0.018em] text-foreground"
      >
        {t(lead)}
        <br />
        {t(tail)}
      </h2>
      {/* The first line of the text sits on the heading's first baseline. */}
      <div className="max-w-[52ch] text-pretty text-[17px] leading-[1.6] text-muted md:pt-[0.4em]">
        {children}
      </div>
    </section>
  );
}

export function Claims() {
  const t = useT();
  return (
    <div className={COLUMN}>
      <Claim id="landing-agents" lead="landing.agentsTitleLead" tail="landing.agentsTitleTail">
        <p>{t('landing.agentsDetail')}</p>
        <ul
          aria-label={t('landing.agentsLabel')}
          className="mt-5 flex flex-wrap gap-x-5 gap-y-1.5 text-[15px] font-medium leading-7 text-foreground"
        >
          {AGENTS.map((agent) => (
            <li key={agent} className="whitespace-nowrap">
              {agent}
            </li>
          ))}
        </ul>
      </Claim>
      <Claim
        id="landing-continue"
        lead="landing.continueTitleLead"
        tail="landing.continueTitleTail"
      >
        <p>{t('landing.continueLede')}</p>
      </Claim>
      <Claim id="landing-memory" lead="landing.learnTitleLead" tail="landing.learnTitleTail">
        <p>{t('landing.learnLede')}</p>
      </Claim>
      <Claim
        id="landing-agentability"
        lead="landing.agentabilityTitleLead"
        tail="landing.agentabilityTitleTail"
      >
        <p>
          {t('landing.agentabilityLedeBefore')}
          <a
            href={COURSE_URL}
            target="_blank"
            rel="noopener noreferrer"
            className="ui-focus-ring whitespace-nowrap rounded-sm text-foreground underline decoration-border-strong/60 underline-offset-[3px] transition-colors hover:decoration-foreground"
          >
            {t('landing.courseLink')}
          </a>
          {t('landing.agentabilityLedeAfter')}
        </p>
      </Claim>
      <Claim id="landing-free" lead="landing.freeTitleLead" tail="landing.freeTitleTail">
        <p>{t('landing.freeLede')}</p>
      </Claim>
    </div>
  );
}

export function ClosingSection({ actions }: { actions: ReactNode }) {
  const t = useT();
  return (
    <section
      aria-labelledby="landing-closing"
      className={`${COLUMN} flex flex-col items-center py-24 text-center sm:py-36`}
    >
      <h2
        id="landing-closing"
        className="text-balance font-title text-[clamp(33px,5vw,54px)] font-semibold leading-[1.04] tracking-[-0.02em] text-foreground"
      >
        {t('landing.closingTitle')}
      </h2>
      <div className="mt-8 flex flex-wrap justify-center gap-3">{actions}</div>
    </section>
  );
}

// Heights differ so the marks look the same size.
const SUPPORTERS = [
  { id: 'seas', name: 'Harvard SEAS', href: 'https://seas.harvard.edu/', size: 'h-9 sm:h-11' },
  { id: 'nvidia', name: 'NVIDIA', href: 'https://www.nvidia.com/', size: 'h-[18px] sm:h-[22px]' },
  { id: 'google', name: 'Google', href: 'https://about.google/', size: 'h-6 sm:h-7' },
  { id: 'lambda', name: 'Lambda', href: 'https://lambda.ai/', size: 'h-[22px] sm:h-[26px]' },
] as const;

export function AcknowledgementsSection() {
  const t = useT();
  return (
    <section aria-labelledby="landing-acknowledgements" className={`${COLUMN} pb-14 sm:pb-20`}>
      <div className="flex flex-col items-center gap-5 border-t border-border pt-10 text-center">
        <h2 id="landing-acknowledgements" className="text-[13px] text-muted">
          {t('landing.acknowledgementsTitle')}
        </h2>
        <ul className="flex flex-wrap items-center justify-center gap-x-10 gap-y-5 sm:gap-x-14">
          {SUPPORTERS.map(({ id, name, href, size }) => (
            <li key={id}>
              <a
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="ui-focus-ring block rounded-md p-1 text-foreground/60 transition-colors hover:text-foreground"
              >
                <SupporterLogo supporter={id} className={size} />
                <span className="sr-only">{name}</span>
              </a>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
