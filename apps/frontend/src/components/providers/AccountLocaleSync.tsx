'use client';
// The interface language follows an account from browser to browser. At sign-in the browser's
// choice is carried into the account only when it was made signed out or in this account, is not
// stored yet, and is newer; otherwise the account's language applies here. Accounts sharing a
// browser never overwrite each other's.
import { useEffect, useRef, useState } from 'react';
import type { AccountIdentity } from '@/lib/api/accounts';
import { saveAccountLocale } from '@/lib/api/accountSelf';
import {
  browserLocale,
  isLocale,
  markLocaleChoice,
  readLocaleChoice,
  type Locale,
  type LocaleChoice,
} from '@/lib/i18n/locales';
import { useAuth } from './AuthProvider';
import { useLocale } from './LocaleProvider';

function newer(mine: string | null, theirs: string | null | undefined): boolean {
  return mine !== null && (!theirs || Date.parse(mine) > Date.parse(theirs));
}

/** Whether the browser's choice belongs in this account rather than another. */
function carriable(choice: LocaleChoice, accountId: string): boolean {
  return !choice.stored && (choice.owner === '' || choice.owner === accountId);
}

type Identity = AccountIdentity | null | undefined;

/**
 * What a sign-in does: apply the account's language, save the browser's (with its time when
 * carried), or leave both alone.
 */
function planSignIn(
  accountId: string,
  identity: Identity,
  locale: string,
  choice: LocaleChoice,
): { apply: { locale: Locale; chosenAt: string | null } } | { save: string | null } | null {
  const kept = identity?.locale ?? null;
  const keptAt = identity?.locale_chosen_at ?? null;
  const mine = choice.chosenAt !== null && carriable(choice, accountId);
  const carry = mine && newer(choice.chosenAt, keptAt) && locale !== kept;
  if (kept && isLocale(kept) && !carry) return { apply: { locale: kept, chosenAt: keptAt } };
  // The browser's choice is another account's: leave this account's unset.
  if (choice.chosenAt !== null && !mine) return null;
  return { save: carry ? choice.chosenAt : null };
}

export function AccountLocaleSync() {
  const { state } = useAuth();
  // The language asked for, not the one on screen: they differ while a dictionary loads.
  const { requestedLocale: locale, setLocale } = useLocale();
  const user = state.user;
  const applied = useRef<string | null>(null);
  const saved = useRef<string | null>(null);
  // The browser's own choice is read as `LocaleProvider` mounts, after this mounts; until then
  // `locale` is what the server guessed, which must not be stored as anyone's choice.
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);
  useEffect(() => {
    if (!mounted) return;
    if (!user) {
      applied.current = null;
      return;
    }
    let chosenAt: string | null = null;
    if (applied.current !== user.id) {
      applied.current = user.id;
      saved.current = user.identity?.locale ?? null;
      const plan = planSignIn(user.id, user.identity, locale, readLocaleChoice());
      if (plan === null) {
        // Until another is chosen here: the same account read again is not a choice.
        saved.current = locale;
        return;
      }
      if ('apply' in plan) {
        // Kept in this browser too, where a page the server opened in it already shows it.
        if (plan.apply.locale !== locale || plan.apply.locale !== browserLocale())
          setLocale(plan.apply.locale);
        markLocaleChoice({ chosenAt: plan.apply.chosenAt, owner: user.id, stored: true });
        return;
      }
      chosenAt = plan.save;
    } else if (saved.current !== locale) {
      chosenAt = readLocaleChoice().chosenAt;
      markLocaleChoice({ owner: user.id, stored: false });
    }
    if (saved.current === locale) return;
    saved.current = locale;
    void (chosenAt ? saveAccountLocale(locale, chosenAt) : saveAccountLocale(locale))
      .then((answer) => {
        saved.current = answer.locale;
        if (answer.locale && isLocale(answer.locale) && answer.locale !== locale)
          setLocale(answer.locale);
        markLocaleChoice({ chosenAt: answer.chosen_at, owner: user.id, stored: true });
      })
      .catch(() => undefined);
  }, [mounted, user, locale, setLocale]);
  return null;
}
