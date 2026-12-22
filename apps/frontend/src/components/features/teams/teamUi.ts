import type { Locale } from '@/lib/i18n/locales';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { Translator } from '@/lib/i18n/translate';
import { APIError } from '@/lib/utils/errors';

// A row's controls are a line high; a finger gets the full target.
const ROW_HEIGHT = 'min-h-8 [@media(pointer:coarse)]:min-h-11';
export const INPUT = `ui-input ${ROW_HEIGHT} min-w-0`;
export const SECONDARY = `ui-button ui-button-secondary ${ROW_HEIGHT}`;
export const GHOST = `ui-button ui-button-ghost ${ROW_HEIGHT}`;
export const DANGER = `ui-button ui-button-secondary ${ROW_HEIGHT} text-status-error`;
/** What opens under a row: set off by a hairline, with no box of its own. */
export const DETAILS = 'border-t border-border/60 pt-3';

const KNOWN_ERRORS = {
  already_member: 'teams.error.alreadyMember',
  already_owner: 'teams.error.alreadyOwner',
  applicant_not_admitted: 'teams.error.applicantNotAdmitted',
  forbidden: 'teams.error.forbidden',
  invitation_closed: 'teams.error.invitationClosed',
  invitation_limit_reached: 'teams.error.invitationLimit',
  invitation_unavailable: 'teams.error.invitationUnavailable',
  no_longer_member: 'teams.error.noLongerMember',
  not_found: 'teams.error.notFound',
  owner_cannot_leave: 'teams.error.ownerCannotLeave',
  owner_not_admitted: 'teams.error.ownerNotAdmitted',
  request_closed: 'teams.error.requestClosed',
  request_expired: 'teams.error.requestExpired',
  request_pending: 'teams.error.requestPending',
  revision_conflict: 'teams.error.revisionConflict',
  team_full: 'teams.error.teamFull',
  team_limit_reached: 'teams.error.teamLimit',
  unavailable: 'teams.error.unavailable',
} as const;

/** A readable sentence for a team refusal, in the reader's language. */
export function teamErrorMessage(t: Translator, cause: unknown): string {
  if (cause instanceof APIError) {
    // Own entries only: a code of `__proto__` must not find Object.prototype's.
    const key = Object.hasOwn(KNOWN_ERRORS, cause.code)
      ? KNOWN_ERRORS[cause.code as keyof typeof KNOWN_ERRORS]
      : undefined;
    if (key) return t(key);
  }
  return t('teams.error.generic');
}

export function formatTeamTime(locale: Locale, iso: string): string {
  return new Intl.DateTimeFormat(LOCALE_HTML_LANG[locale], {
    dateStyle: 'medium',
    timeStyle: 'short',
  }).format(new Date(iso));
}
