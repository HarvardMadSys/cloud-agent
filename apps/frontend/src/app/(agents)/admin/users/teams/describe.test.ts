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
});
