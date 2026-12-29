import toast from 'react-hot-toast';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

import * as client from '@/lib/api/client';
import { jsonResponse } from '@/lib/api/responseTestSupport';
import { translate, type Translator } from '@/lib/i18n/translate';
import { saveFile } from '@/lib/saveFile';
import type { AttemptLog } from '@/lib/api/agents/spans';
import { attemptLog, text } from '@/test/trajectories';
import { saveLog, saveTaskLog } from './taskLog';

vi.mock('@/lib/saveFile', () => ({ saveFile: vi.fn() }));

const t: Translator = (key, vars) => translate('en', key, vars);

const logOf = (id: number, turn: number, attempt_no: number) =>
  attemptLog([text('one')], { attempt_id: id, job_id: `ajob_${turn}`, turn_no: turn, attempt_no });

/** Turn 1, and the two attempts at turn 2. */
const [FIRST, CUT, LAST] = [logOf(3, 1, 1), logOf(7, 2, 1), logOf(8, 2, 2)];

const record = (attempt_id: number, seq: number) => ({
  record: 'grow',
  attempt_id,
  seq,
  no: 1,
  text: `${attempt_id}.${seq}`,
});

/** What the server answers, by the path it is asked for. */
let answers: Record<string, () => unknown>;
const asked: string[] = [];
const started = vi.spyOn(toast, 'success').mockReturnValue('');

beforeEach(() => {
  asked.length = 0;
  answers = {
    // The newest first, and an attempt that one page could not hold goes on in the next.
    'ajob_2/thread/trajectory': () => ({ attempts: [LAST, CUT], next: '7.0.1' }),
    'ajob_2/thread/trajectory?before=7.0.1': () => ({ attempts: [CUT, FIRST], next: null }),
    'ajob_1/attempts/3/records': () => ({
      records: [record(3, 1), record(3, 2)],
      has_more: true,
      whole: true,
    }),
    'ajob_1/attempts/3/records?after=2': () => ({
      records: [record(3, 3)],
      has_more: false,
      whole: true,
    }),
    'ajob_2/attempts/7/records': () => ({ records: [record(7, 1)], has_more: false, whole: true }),
    'ajob_2/attempts/8/records': () => ({ records: [record(8, 1)], has_more: false, whole: true }),
  };
  vi.spyOn(client, 'fetchWithAuth').mockImplementation(async (path, init) => {
    init?.signal?.throwIfAborted();
    const name = String(path).replace('/v1/agent/jobs/', '');
    asked.push(name);
    return jsonResponse(answers[name]());
  });
});
afterEach(() => {
  vi.mocked(saveFile).mockReset();
  started.mockClear();
});

async function savedLines() {
  const [file, name] = vi.mocked(saveFile).mock.lastCall!;
  const lines = (await file.text()).split('\n').map((line) => JSON.parse(line));
  return { name, type: file.type, lines };
}

it('saves every record of the conversation, the oldest first, with its turn and attempt', async () => {
  await saveTaskLog('ajob_2', 'task-log.ndjson', t);

  expect(await savedLines()).toEqual({
    name: 'task-log.ndjson',
    type: 'application/x-ndjson',
    lines: [
      { turn_no: 1, attempt_no: 1, ...record(3, 1) },
      { turn_no: 1, attempt_no: 1, ...record(3, 2) },
      { turn_no: 1, attempt_no: 1, ...record(3, 3) },
      { turn_no: 2, attempt_no: 1, ...record(7, 1) },
      { turn_no: 2, attempt_no: 2, ...record(8, 1) },
    ],
  });
  expect(asked).toEqual(Object.keys(answers));
  expect(started).toHaveBeenCalledExactlyOnceWith('Download started: task-log.ndjson');
});

it('saves only the attempts it is given, and reads what they are from no page', async () => {
  const attempts: readonly AttemptLog[] = [CUT, LAST];
  await saveLog(attempts, 'run-2-log.ndjson', t);

  expect((await savedLines()).lines.map(({ text: said }) => said)).toEqual(['7.1', '8.1']);
  expect(asked).toEqual(['ajob_2/attempts/7/records', 'ajob_2/attempts/8/records']);
});

it('says that some records are not there yet', async () => {
  answers['ajob_1/attempts/3/records'] = () => ({ records: [], has_more: false, whole: false });
  await saveTaskLog('ajob_2', 'task-log.ndjson', t);

  expect((await savedLines()).lines).toHaveLength(2);
  expect(started).toHaveBeenCalledExactlyOnceWith(
    'Download started: task-log.ndjson. Some records of earlier runs are not in it yet.',
  );
});

it('saves nothing when a part of it could not be read', async () => {
  answers['ajob_2/attempts/8/records'] = () => {
    throw new Error('offline');
  };
  await expect(saveTaskLog('ajob_2', 'task-log.ndjson', t)).rejects.toThrow('offline');
  expect(saveFile).not.toHaveBeenCalled();
  expect(started).not.toHaveBeenCalled();
});

it.each([
  ['while the turns are read', 'ajob_2/thread/trajectory'],
  ['while the records are read', 'ajob_1/attempts/3/records'],
  ['as the last record comes', 'ajob_2/attempts/8/records'],
])('saves nothing for a reader who left %s', async (_, path) => {
  const controller = new AbortController();
  const said = answers[path];
  answers[path] = () => {
    controller.abort();
    return said();
  };
  await expect(
    saveTaskLog('ajob_2', 'task-log.ndjson', t, controller.signal),
  ).rejects.toMatchObject({ name: 'AbortError' });
  expect(asked.at(-1)).toBe(path);
  expect(saveFile).not.toHaveBeenCalled();
});
