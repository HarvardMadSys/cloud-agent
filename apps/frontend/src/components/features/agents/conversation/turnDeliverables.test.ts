import { describe, expect, it } from 'vitest';
import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import { NO_TRAJECTORY, withRead } from '@/lib/trajectory/trajectory';
import { attemptLog, happened, text, told } from '@/test/trajectories';
import { createRecordedOutputsReader } from './recordedTurnOutputs';

type Told = ReturnType<typeof told>;

const JOB: Pick<AgentJobApi, 'id' | 'state' | 'published_pr_url' | 'current_attempt_id'> = {
  id: 'old-turn',
  state: 'succeeded',
  current_attempt_id: 2,
  published_pr_url: null,
};

function patch(path = 'src/app.tsx'): string {
  return [
    `diff --git a/${path} b/${path}`,
    'index 111..222 100644',
    `--- a/${path}`,
    `+++ b/${path}`,
    '@@ -1,2 +1,2 @@',
    ' context',
    '-old',
    '+new',
    '',
  ].join('\n');
}

const diff = (output: unknown, fields: Partial<ToldSpan> = {}) =>
  happened('diff', {}, { output, ...fields });
/** The attempt that `JOB` ended with, unless `fields` name another. */
const log = (spans: Told[], fields: Partial<AttemptLog> = {}) =>
  attemptLog(spans, { job_id: JOB.id, attempt_id: 2, ...fields });
const held = (...logs: AttemptLog[]) => withRead(NO_TRAJECTORY, logs);
/** The outputs of `job` alone, whose attempt recorded `spans`. */
const outputsOf = (job: typeof JOB, spans: Told[]) =>
  createRecordedOutputsReader()([job], held(log(spans, { job_id: job.id }))).get(job.id) ?? null;

describe('recorded turn outputs', () => {
  it('keeps the producing turn identity and exact recorded file lines', () => {
    const outputs = outputsOf(JOB, [diff(patch())]);
    expect(outputs).toEqual({
      jobId: 'old-turn',
      files: [
        expect.objectContaining({
          path: 'src/app.tsx',
          add: 1,
          del: 1,
          lines: expect.arrayContaining([
            { marker: 'add', text: '+new' },
            { marker: 'del', text: '-old' },
          ]),
        }),
      ],
    });
  });

  it('does not attach another turn or a superseded attempt to a historical result', () => {
    const others = [
      log([diff(patch('later-turn.tsx'))], { job_id: 'later-turn', attempt_id: 5 }),
      log([diff(patch('superseded.tsx'))], { attempt_id: 1 }),
    ];
    const read = createRecordedOutputsReader();
    expect(read([JOB], held(...others, log([diff(patch())]))).get(JOB.id)?.files).toEqual([
      expect.objectContaining({ path: 'src/app.tsx' }),
    ]);
    expect(read([JOB], held(...others)).get(JOB.id)).toBeNull();
  });

  it('takes the newest snapshot and does not combine it with an earlier one', () => {
    const outputs = outputsOf(JOB, [diff(patch('earlier.tsx')), diff(patch('newest.tsx'))]);
    expect(outputs?.files.map((file) => file.path)).toEqual(['newest.tsx']);
  });

  it.each(['queued', 'running'] as const)(
    'does not advertise outputs while a turn is %s',
    (state) => {
      expect(
        outputsOf({ ...JOB, state, published_pr_url: 'https://github.com/a/b/pull/1' }, [
          diff(patch()),
        ]),
      ).toBeNull();
    },
  );

  it('keeps direct recorded PRs usable when no native file diff exists', () => {
    expect(outputsOf({ ...JOB, published_pr_url: 'https://github.com/a/b/pull/1' }, [])).toEqual({
      jobId: 'old-turn',
      files: [],
      prUrl: 'https://github.com/a/b/pull/1',
    });
  });

  it('ignores prose, generated artifact guesses, and unsafe link schemes', () => {
    expect(
      outputsOf({ ...JOB, published_pr_url: 'javascript:alert(1)' }, [
        text('Created src/app.tsx and report.png'),
      ]),
    ).toBeNull();
  });

  it.each<[string, Told]>([
    ['as long as a preview may be', diff(patch().padEnd(4000, ' '))],
    ['said to be cut', diff(patch(), { facts: { output_truncated: true } })],
    ['without the end of its hunk', diff(patch().replace('+new\n', ''))],
    ['that only says something changed', diff(null, { data: { changed: true } })],
  ])('rejects a diff %s, and goes back to no earlier one', (_which, last) => {
    expect(outputsOf(JOB, [diff(patch()), last])).toBeNull();
  });

  it('rejects bare change markers that cannot form an accurate action', () => {
    expect(outputsOf(JOB, [diff('diff --git "a/spaced file.ts" "b/spaced file.ts"')])).toBeNull();
    expect(outputsOf(JOB, [diff('diff --git a/file.ts b/file.ts')])).toBeNull();
  });

  it('names a file Git quoted by its decoded path, wherever it is listed', () => {
    const quoted = [
      'diff --git "a/\\346\\226\\207\\346\\241\\243.md" "b/\\346\\226\\207\\346\\241\\243.md"',
      'index ce01362..3b18e51 100644',
      '--- "a/\\346\\226\\207\\346\\241\\243.md"',
      '+++ "b/\\346\\226\\207\\346\\241\\243.md"',
      '@@ -1 +1 @@',
      '-hello',
      '+hello world',
      '',
    ].join('\n');
    expect(outputsOf(JOB, [diff(`${patch()}${quoted}`)])?.files).toEqual([
      expect.objectContaining({ path: 'src/app.tsx', add: 1, del: 1 }),
      expect.objectContaining({ path: '文档.md', add: 1, del: 1 }),
    ]);
    expect(outputsOf(JOB, [diff(`${quoted}${patch()}`)])?.files).toEqual([
      expect.objectContaining({ path: '文档.md', add: 1, del: 1 }),
      expect.objectContaining({ path: 'src/app.tsx', add: 1, del: 1 }),
    ]);
  });

  it('rejects ambiguous paths and repeated file snapshots rather than opening the wrong file', () => {
    expect(outputsOf(JOB, [diff(patch('folder b/nested/file.ts'))])).toBeNull();
    expect(outputsOf(JOB, [diff(`${patch()}${patch()}`)])).toBeNull();
  });

  it('retains binary changes without inventing zero additions or removals', () => {
    const binary = [
      'diff --git a/artifact.png b/artifact.png',
      'index 111..222 100644',
      'Binary files a/artifact.png and b/artifact.png differ',
    ].join('\n');
    expect(outputsOf(JOB, [diff(binary)])?.files).toEqual([
      { path: 'artifact.png', lines: [{ marker: 'ctx', text: binary.split('\n')[2] }] },
    ]);
  });

  it('does not misattribute attempt-scoped output when attempt identity is unknown', () => {
    expect(outputsOf({ ...JOB, current_attempt_id: null }, [diff(patch())])).toBeNull();
  });
});

describe('the outputs of a conversation, read again and again', () => {
  const reader = createRecordedOutputsReader;

  it('are each turn’s own, and their objects stay while another turn streams', () => {
    const read = reader();
    const later = { ...JOB, id: 'later-turn', state: 'running' as const };
    const done = log([diff(patch())]);
    const running = log([text('Loo', { state: 'open' })], { job_id: later.id, status: 'running' });
    const before = read([JOB, later], held(done, running));
    const more = { ...running, spans: [{ ...running.spans[0], output: 'Looking' }] };
    const after = read([{ ...JOB }, later], held(done, more));

    expect(before.get(JOB.id)?.files[0].path).toBe('src/app.tsx');
    expect(after.get(JOB.id)).toBe(before.get(JOB.id));
    expect(after.get(later.id)).toBeNull();
  });

  it('follow a newer diff, and a diff that is told again', () => {
    const read = reader();
    const pathOf = (...spans: Told[]) =>
      read([JOB], held(log(spans)))
        .get(JOB.id)
        ?.files.map(({ path }) => path);
    const first = diff(patch('first.tsx'));

    expect(pathOf(first)).toEqual(['first.tsx']);
    expect(pathOf(first, diff(patch('latest.tsx')))).toEqual(['latest.tsx']);
    expect(pathOf(first, diff(patch('replacement.tsx')))).toEqual(['replacement.tsx']);
    expect(pathOf(first)).toEqual(['first.tsx']);
  });

  it('are those of the attempt that a retry began', () => {
    const read = reader();
    const old = log([diff(patch('old.tsx'))]);
    const next = log([diff(patch('new.tsx'))], { attempt_id: 3, attempt_no: 2 });
    const retried = { ...JOB, current_attempt_id: 3 };

    expect(read([JOB], held(old, next)).get(JOB.id)?.files[0].path).toBe('old.tsx');
    expect(read([retried], held(old)).get(JOB.id)).toBeNull();
    expect(read([retried], held(old, next)).get(JOB.id)?.files[0].path).toBe('new.tsx');
  });

  it('take a new state and pull request without reading the diff again', () => {
    const read = reader();
    const trajectory = held(log([diff(patch())]));
    const outputs = (job: Partial<typeof JOB> = {}) =>
      read([{ ...JOB, ...job }], trajectory).get(JOB.id);
    const files = outputs()?.files;
    const withPr = outputs({ published_pr_url: 'https://github.com/a/b/pull/1' });

    expect(withPr).toMatchObject({ prUrl: 'https://github.com/a/b/pull/1' });
    expect(withPr?.files).toBe(files);
    expect(outputs({ published_pr_url: 'https://github.com/a/b/pull/2' })?.prUrl).toBe(
      'https://github.com/a/b/pull/2',
    );
    expect(outputs({ published_pr_url: 'javascript:alert(1)' })?.prUrl).toBeUndefined();
    expect(outputs({ state: 'running' })).toBeNull();
    expect(outputs({ state: 'failed' })?.files).toBe(files);
  });

  it('keep each turn’s pull request to itself where the attempt is not known', () => {
    const published = {
      ...JOB,
      current_attempt_id: null,
      published_pr_url: 'https://github.com/a/b/pull/1',
    };
    const results = reader()(
      [published, { ...JOB, id: 'unpublished' }],
      held(log([diff(patch())])),
    );
    expect(results.get(JOB.id)).toEqual({
      jobId: JOB.id,
      files: [],
      prUrl: 'https://github.com/a/b/pull/1',
    });
    expect(results.get('unpublished')).toBeNull();
  });
});
