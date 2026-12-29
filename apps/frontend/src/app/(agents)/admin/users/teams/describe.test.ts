import { describe, expect, it } from 'vitest';

import type { AdminTeamAuditEvent, AdminTeamPerson } from '@/lib/api/adminTeams';
import { translate, type Translator } from '@/lib/i18n/translate';
import { describeTeamEvent } from './describe';

const english: Translator = (key, vars) => translate('en', key, vars);
const person = (user_id: string): AdminTeamPerson => ({
  user_id,
  display_name: '',
  email: null,
  avatar_data_url: '',
});

describe('describeTeamEvent', () => {
  it('tells two members with no name and no email apart by their short ids', () => {
    const event = (target: AdminTeamPerson) =>
      ({
        action: 'member_removed',
        actor: person('actor'),
        target_user: target,
      }) as AdminTeamAuditEvent;
    expect(describeTeamEvent(event(person('01M6DMPERW045CW6')), english)).toBe(
      'Removed Unnamed user (…045CW6)',
    );
    expect(describeTeamEvent(event(person('01NOTHERUSER0001')), english)).toBe(
      'Removed Unnamed user (…ER0001)',
    );
  });

  it('names a person by profile name, then email, then unnamed with the id', () => {
    const removed = (change: Partial<AdminTeamPerson>) =>
      describeTeamEvent(
        {
          action: 'member_removed',
          actor: person('actor'),
          target_user: { ...person('u1'), ...change },
        } as AdminTeamAuditEvent,
        english,
      );
    expect(removed({ display_name: 'Ada', email: 'ada@example.com' })).toBe('Removed Ada');
    expect(removed({ email: 'ada@example.com' })).toBe('Removed ada@example.com');
    expect(removed({})).toBe('Removed Unnamed user (u1)');
    expect(removed({ email: '' })).toBe('Removed Unnamed user (u1)');
  });

  it('says an action it has no words for as the server names it, and nobody as someone', () => {
    const event = { actor: person('actor'), target_user: null } as AdminTeamAuditEvent;
    expect(describeTeamEvent({ ...event, action: 'team_frozen' as 'team_created' }, english)).toBe(
      'team_frozen',
    );
    expect(describeTeamEvent({ ...event, action: 'member_removed' }, english)).toBe(
      'Removed someone',
    );
  });
});
