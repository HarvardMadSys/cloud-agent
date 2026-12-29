// How a team's page words one entry of its history. Who did it is shown beside it, so the sentence
// says what they did, naming whoever it was done to.
import type { AdminTeamAuditEvent, AdminTeamPerson } from '@/lib/api/adminTeams';
import { personName } from '@/lib/api/adminTeams';
import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import { shortId } from '@/lib/shortId';

const SENTENCES: Record<string, TranslationKey> = {
  team_created: 'adminTeams.event.created',
  team_renamed: 'adminTeams.event.renamed',
  team_deleted: 'adminTeams.event.deleted',
  invitation_created: 'adminTeams.event.linkCreated',
  invitation_revoked: 'adminTeams.event.linkRevoked',
  join_requested: 'adminTeams.event.asked',
  join_approved: 'adminTeams.event.approved',
  join_declined: 'adminTeams.event.declined',
  member_left: 'adminTeams.event.left',
  member_removed: 'adminTeams.event.removed',
  member_role_changed: 'adminTeams.event.roleChanged',
  ownership_transferred: 'adminTeams.event.handedOver',
  environment_created: 'adminTeams.event.environmentCreated',
  environment_updated: 'adminTeams.event.environmentChanged',
  environment_archived: 'adminTeams.event.environmentRemoved',
};

/** A name, an email, or Unnamed user with the end of the id. */
const nameOf = (person: AdminTeamPerson, t: Translator) =>
  personName(person) ??
  (person.email || t('adminAccounts.unnamedWithId', { id: shortId(person.user_id) }));

export function describeTeamEvent(event: AdminTeamAuditEvent, t: Translator): string {
  const sentence = SENTENCES[event.action];
  if (!sentence) return event.action;
  const person = event.target_user ? nameOf(event.target_user, t) : t('adminTeams.event.someone');
  return t(sentence, { person });
}
