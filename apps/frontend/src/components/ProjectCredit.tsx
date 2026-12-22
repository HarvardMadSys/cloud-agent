'use client';

// Where Cloud Agent is built: the MaDSys group (Measurement and Design of
// Computer Systems) at the Harvard John A. Paulson School of Engineering and
// Applied Sciences. Every deployment shows it, as every deployment shows the
// version it runs: it credits the code, not whoever runs this deployment, which
// names itself in Admin (`site.org_name`). The names are proper nouns and stay
// as written in every language; only the words before them are translated.

import { useT } from '@/components/providers/LocaleProvider';

export const SEAS_URL = 'https://seas.harvard.edu/';
export const MADSYS_URL = 'https://madsys.seas.harvard.edu/';

/**
 * Harvard SEAS · MaDSys, each a link that opens in a new tab. The spaces are
 * text, so a screen reader and a copy keep the words apart.
 */
function CreditLinks({ linkClassName }: { linkClassName: string }) {
  return (
    <>
      <a href={SEAS_URL} target="_blank" rel="noopener noreferrer" className={linkClassName}>
        Harvard SEAS
      </a>{' '}
      <span aria-hidden="true">·</span>{' '}
      <a href={MADSYS_URL} target="_blank" rel="noopener noreferrer" className={linkClassName}>
        MaDSys
      </a>
    </>
  );
}

/**
 * Beside the app's name in a public page's header, in the serif of the
 * institutional pages (Terms, Team). A phone's header keeps only the brand and
 * the account links, so the credit starts at `md`; the footer has it at every
 * width.
 */
export function HeaderCredit() {
  const t = useT();
  return (
    <p className="hidden shrink-0 whitespace-nowrap border-l border-border pl-3 font-serif text-[13px] text-secondary md:block">
      <span className="sr-only">{t('credit.builtAt')} </span>
      <CreditLinks linkClassName="ui-focus-ring rounded-sm transition-colors hover:text-accent" />
    </p>
  );
}

/** The footer's credit, which every page shows: Built at Harvard SEAS · MaDSys. */
export function FooterCredit({ linkClassName }: { linkClassName: string }) {
  const t = useT();
  return (
    <span className="whitespace-nowrap">
      {t('credit.builtAt')} <CreditLinks linkClassName={linkClassName} />
    </span>
  );
}
