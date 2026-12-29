import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';
import { forkRefusedEn } from '@/lib/i18n/dictionaries/forkRefused';
import { APIError } from '@/lib/utils/errors';
import { forkFailure } from './forkRefused';

const BACKEND = join(process.cwd(), '../backend');
/** The Python with each string that is written over several lines put together. */
const service = [
  'cloud_agent/application/session_fork.py',
  'cloud_agent_host/driver_errors.py',
  'cloud_agent_host/supervisor/workspace_copy.py',
]
  .map((path) => readFileSync(join(BACKEND, path), 'utf8').replace(/"\s*\n\s*"/g, ''))
  .join('\n');

describe('the sentences the service says about a fork it did not make', () => {
  it('are written here as the service writes them', () => {
    const { 'fork.refused.pointUnknownEarlier': earlier, ...now } = forkRefusedEn;
    expect(Object.values(now).filter((text) => !service.includes(`"${text}"`))).toEqual([]);
    expect(service).not.toContain(earlier);
  });

  it('are found by their text, and any other is shown as it came', () => {
    const refused = (text: string) => forkFailure(new APIError('native_fork_failed', text, 409));
    expect(refused(forkRefusedEn['fork.refused.slots'])).toEqual({ key: 'fork.refused.slots' });
    expect(refused('Another reason.')).toEqual({ text: 'Another reason.' });
  });
});
