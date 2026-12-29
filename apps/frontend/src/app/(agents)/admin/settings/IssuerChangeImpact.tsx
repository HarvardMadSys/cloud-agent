'use client';
// A sign-in provider link is stored as the issuer and the subject together, so changing the Issuer
// setting leaves every link made at the old one matching nothing. The review of that change counts
// those accounts, and Save waits for the count.
import { useEffect, useRef, useState, type ComponentProps } from 'react';

import type { ConsequenceCount } from '@/components/features/admin/values/ValueReview';
import { getProviderLinks, type ProviderLinks } from '@/lib/api/accountAdmin';
import { getErrorMessage } from '@/lib/utils/errors';
import { countOf } from '../shared';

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

/** Counts the accounts linked at the issuer that `change` leaves, and says what becomes of them. */
export function IssuerConsequence({ change, after, onCounted }: ComponentProps<ConsequenceCount>) {
  const issuer = String(change.from).trim();
  const unlinks = issuer !== String(after).trim();
  const [answer, setAnswer] = useState<{ of: string; links?: ProviderLinks; error?: string }>();
  // One for another issuer says nothing about this one.
  const { links, error } = answer?.of === issuer ? answer : {};
  const counted = useRef(onCounted);
  counted.current = onCounted;
  useEffect(() => {
    if (!unlinks) return undefined;
    const controller = new AbortController();
    setAnswer(undefined);
    getProviderLinks(issuer, controller.signal)
      .then((links) => {
        if (!controller.signal.aborted) setAnswer({ of: issuer, links });
      })
      .catch((cause: unknown) => {
        if (!controller.signal.aborted) setAnswer({ of: issuer, error: getErrorMessage(cause) });
      });
    return () => controller.abort();
  }, [issuer, unlinks]);
  const counting = unlinks && !links && !error;
  useEffect(() => {
    if (!counting) counted.current();
  }, [counting, issuer]);
  const text = error
    ? `Could not count the accounts linked at the current issuer: ${error}`
    : links
      ? unlinkSentence(links)
      : counting
        ? 'Counting accounts'
        : 'The issuer stays the same, so no account is unlinked.';
  // The note is a warning; only a count of accounts it unlinks keeps that colour.
  return (
    <span role="status" className={links && links.accounts > 0 ? undefined : 'text-secondary'}>
      {text}
    </span>
  );
}
