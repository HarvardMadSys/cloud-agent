'use client';
// A sign-in provider link is stored as the issuer and the subject together, so
// changing the Issuer setting leaves every link made at the old issuer matching
// nothing. The review of that change counts those accounts
// (GET /v1/admin/accounts/provider-links), the administrators among them,
// whether the administrator reviewing is one, and how many have no other way to
// sign in, so cannot sign in to link again. Apply waits for the count; a count
// that fails says so and leaves Apply to the administrator, as the account
// confirmations do. English, as the settings page is.
import { useEffect, useState } from 'react';

import type { AdminSettingValue } from '@/lib/api/adminSettings';
import { getProviderLinks, type ProviderLinks } from '@/lib/api/accountAdmin';
import { getErrorMessage } from '@/lib/utils/errors';

export const ISSUER_KEY = 'sign_in_provider.issuer';

function plural(count: number, one: string, other: string): string {
  return `${count} ${count === 1 ? one : other}`;
}

/** The sentence the review shows for `links`. */
export function unlinkSentence(links: ProviderLinks): string {
  if (links.accounts === 0)
    return 'No account is linked at the current issuer, so none is unlinked.';
  let sentence = `Unlinks ${plural(links.accounts, 'account', 'accounts')}`;
  // The administrator reviewing is one of the administrators counted, when linked.
  if (links.administrators > 0) {
    sentence += `, including ${plural(links.administrators, 'administrator', 'administrators')}`;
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
 * The saved issuer whose links a change of `key` from `current` to `next`
 * unlinks, or null. Clearing the Issuer turns provider sign-in off, and links
 * made at it match again once it is set back, so only a replacement unlinks.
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

/** The accounts linked at `issuer`, what a review shows of them and whether Apply waits. */
export interface IssuerLinks {
  links: ProviderLinks | null;
  error: string | null;
  /** Still being counted: the review holds Apply until it is. */
  counting: boolean;
}

/**
 * Count the accounts linked at `issuer`, once for each review that changes it
 * away; nothing when `issuer` is null.
 */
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

/**
 * How many accounts a change away from the saved issuer unlinks, said under
 * the change in its review, where a review row's note goes.
 */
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
