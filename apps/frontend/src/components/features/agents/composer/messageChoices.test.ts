import { beforeEach, describe, expect, it, vi } from 'vitest';

import { listSkills } from '@/lib/api/skills';
import { TEST_CONNECTION } from '@/test/connectionConfig';
import { messageModel, messageSkills } from './messageChoices';

vi.mock('@/lib/api/skills', () => ({ listSkills: vi.fn() }));

const skill = (id: number) => ({ id, name: `Skill ${id}`, description: '', revision: 1 });

beforeEach(() => {
  vi.mocked(listSkills)
    .mockReset()
    .mockResolvedValue([skill(1), skill(2)] as never);
});

it('names the model, its source and the level, Auto included', () => {
  const choice = { model: 'large', connectionId: TEST_CONNECTION };
  const large = { model: 'large', model_connection_id: TEST_CONNECTION };
  expect(messageModel(choice, 'high')).toEqual({ ...large, reasoning_effort: 'high' });
  expect(messageModel(choice, '')).toEqual({ ...large, reasoning_effort: 'auto' });
});

describe('the skills of a message', () => {
  it('are the owner’s pick, also when it is none or a deleted one', async () => {
    expect(await messageSkills([skill(1)], [skill(1)], [])).toEqual({ skill_ids: [1] });
    expect(await messageSkills([skill(9)], [skill(9)], [])).toEqual({ skill_ids: [9] });
    expect(await messageSkills([], [], [])).toEqual({ skill_ids: [] });
  });

  it('are named when a waiting message names others, which this one would inherit', async () => {
    expect(await messageSkills(null, [], [{ skill_ids: [1] }])).toEqual({ skill_ids: [] });
    expect(await messageSkills(null, [skill(2)], [{ skill_ids: [] }])).toEqual({ skill_ids: [2] });
    // The last one names the same, but it may be deleted before this message goes.
    expect(await messageSkills(null, [], [{ skill_ids: [1] }, { skill_ids: [] }])).toEqual({
      skill_ids: [],
    });
  });

  it('are named without one that was deleted, which would have the message refused', async () => {
    const shown = [skill(2), skill(9)];
    expect(await messageSkills(null, shown, [{ skill_ids: [] }])).toEqual({ skill_ids: [2] });
    vi.mocked(listSkills).mockRejectedValue(new TypeError('Load failed'));
    expect(await messageSkills(null, shown, [{ skill_ids: [] }])).toEqual({ skill_ids: [2, 9] });
  });

  it('are inherited while no waiting message changes them, so a deleted one is kept', async () => {
    expect(await messageSkills(null, [skill(9)], [])).toEqual({});
    const same = [{ skill_ids: null }, { skill_ids: [9] }];
    expect(await messageSkills(null, [skill(9)], same)).toEqual({});
    expect(listSkills).not.toHaveBeenCalled();
  });
});
