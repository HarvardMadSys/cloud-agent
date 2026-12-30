import { describe, expect, it } from 'vitest';

import { questionAt, type Question } from './conflicts';
import { field } from './editorTestFixture';

const turns = field('turns', 'number');
const password = field('password', 'secret', { sentTo: ['host'] });
const ben = { by: 'Ben Holt', at: '2026-12-29T12:00:00Z' };
const nowhere = () => undefined;

describe('the question about a value that somebody else changed', () => {
  const theirs: Question = { value: 12, revision: 4, ...ben };

  it('names who changed it while what was read is no newer, or says the same', () => {
    expect(questionAt(turns, 6, { value: 6, revision: 3 }, theirs, nowhere)).toBe(theirs);
    expect(questionAt(turns, 6, { value: 12, revision: 5 }, theirs, nowhere)).toBe(theirs);
  });

  it('names nobody where it was changed again since', () => {
    expect(questionAt(turns, 6, { value: 20, revision: 5 }, theirs, nowhere)).toEqual({
      value: 20,
      revision: 5,
    });
  });

  it('is none once the value is again what mine was made from', () => {
    expect(questionAt(turns, 6, { value: 6, revision: 5 }, theirs, nowhere)).toBeNull();
  });

  it('names nobody for a place of a secret that was changed again since', () => {
    const moved = {
      value: false,
      revision: 4,
      destinations: [{ key: 'host', value: 'b', ...ben }],
    };
    const asked = (value: string, revision: number) =>
      questionAt(password, false, { value: false, revision }, moved, () => ({ value, revision }));
    expect(asked('a', 3)).toEqual(moved);
    expect(asked('b', 5)).toEqual(moved);
    expect(asked('c', 5)?.destinations).toEqual([{ key: 'host', value: 'c' }]);
  });
});
