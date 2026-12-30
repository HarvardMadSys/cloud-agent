import { describe, expect, it } from 'vitest';
import { forkRefusedEn } from '@/lib/i18n/dictionaries/forkRefused';
import { APIError } from '@/lib/utils/errors';
import { forkFailure } from './forkRefused';

describe('the sentences the service says about a fork it did not make', () => {
  it('are found by their text, and any other is shown as it came', () => {
    const refused = (text: string) => forkFailure(new APIError('native_fork_failed', text, 409));
    expect(refused(forkRefusedEn['fork.refused.slots'])).toEqual({ key: 'fork.refused.slots' });
    expect(refused('Another reason.')).toEqual({ text: 'Another reason.' });
  });
});
