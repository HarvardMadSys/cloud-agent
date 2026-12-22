'use client';
// A sign-in provider link is stored as the issuer and the subject together, so changing the Issuer
// setting leaves every link made at the old one matching nothing. The review of that change counts
// those accounts, and Apply waits for the count.
import { useEffect, useState } from 'react';

import type { AdminSettingValue } from '@/lib/api/adminSettings';
import { getProviderLinks, type ProviderLinks } from '@/lib/api/accountAdmin';
import { getErrorMessage } from '@/lib/utils/errors';

import { countOf } from '../hosts/format';

export const ISSUER_KEY = 'sign_in_provider.issuer';

export function unlinkSentence(links: ProviderLinks): string {
  if (links.accounts === 0)
    return 'No account is linked at the current issuer, so none is unlinked.';
  let sentence = `Unlinks ${countOf(links.accounts, 'account', 'accounts')}`;
  if (links.administrators > 0) {
    sentence += `, including ${countOf(links.administrators, 'administrator', 'administrators')}`;
    if (links.includes_you) sentence += ' (you are one)';
  }
  sentence += '.';
  if (links.provider_only > 0) {
    const all = links.provider_only === links.accounts;
    const who = all
      ? links.accounts === 1
        ? 'It signs'
        : 'They all sign'
      : `${links.provider_only} of them ${links.provider_only === 1 ? 'signs' : 'sign'}`;
    sentence += ` ${who} in only with the provider, so cannot sign in to link again.`;
  }
  return sentence;
}

/**
 * The saved issuer whose links this change unlinks, or null. Clearing the Issuer only turns
 * provider sign-in off: its links match again once it is set back.
 */
export function unlinkedIssuer(
  key: string,
  current: AdminSettingValue,
  next: AdminSettingValue,
): string | null {
  if (key !== ISSUER_KEY) return null;
  const issuer = typeof current === 'string' ? current.trim() : '';
  const replacement = typeof next === 'string' ? next.trim() : '';
  return issuer !== '' && replacement !== '' && issuer !== replacement ? issuer : null;
}

export interface IssuerLinks {
  links: ProviderLinks | null;
  error: string | null;
  /** The review holds Apply until the count is in. */
  counting: boolean;
}

/** Counts the accounts linked at `issuer`; nothing when it is null. */
export function useProviderLinks(issuer: string | null): IssuerLinks {
  const [links, setLinks] = useState<ProviderLinks | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (issuer === null) return;
    const controller = new AbortController();
    setLinks(null);
    setError(null);
    getProviderLinks(issuer, controller.signal)
      .then(setLinks)
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setError(getErrorMessage(cause));
      });
    return () => controller.abort();
  }, [issuer]);
  return { links, error, counting: issuer !== null && !links && !error };
}

export function IssuerChangeImpact({ links, error }: IssuerLinks) {
  const text = error
    ? `Could not count the accounts linked at the current issuer: ${error}`
    : links
      ? unlinkSentence(links)
      : 'Counting the accounts linked at the current issuer…';
  // The note is a warning; only a count of accounts it unlinks keeps that colour.
  return (
    <span role="status" className={links && links.accounts > 0 ? undefined : 'text-secondary'}>
      {text}
    </span>
  );
}
