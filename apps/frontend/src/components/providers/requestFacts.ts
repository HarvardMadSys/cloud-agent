'use client';

import { useEffect, useState } from 'react';
import type { SessionUserApi } from '@/lib/api/session';
import type { Locale } from '@/lib/i18n/locales';
import type { Dictionary } from '@/lib/i18n/translate';

/** What the server that rendered the page knew about the request for it. */
export interface RequestFacts {
  /**
   * False when the request is known not to be signed in: it carried no session, or one that has
   * ended.
   */
  sessionCookie?: boolean;
  /** The account the control plane named for the request's session. */
  user?: SessionUserApi;
  /** The language the page was rendered in. */
  locale?: Locale;
  /** The strings of `locale` sent with the page. */
  strings?: Partial<Dictionary>;
}

const UNKNOWN: RequestFacts = {};

// Set in the browser alone, by an effect: on the server it would be every request's.
let spent = false;

/**
 * The facts as the document arrived with them. They describe one request, so they count for the
 * document load that carried them and no later: a payload read again or from the router's cache
 * changes nothing here, and a tree mounted again, as after an error, asks for the session itself.
 * By then the reader may have signed out or switched accounts.
 */
export function useRequestFacts(facts: RequestFacts): RequestFacts {
  const [arrived] = useState(() => (spent ? UNKNOWN : facts));
  useEffect(() => {
    spent = true;
  }, []);
  return arrived;
}

/** For tests, which load several documents in one module. */
export function resetRequestFacts(): void {
  spent = false;
}
