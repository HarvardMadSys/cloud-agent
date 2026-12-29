import { afterEach, describe, expect, it, vi } from 'vitest';

import { loadDictionary, translate, type Translator } from '@/lib/i18n/translate';
import type { AgentJobApi } from '@/lib/api/agents';
import type { ToldSpan } from '@/lib/trajectory/spans';
import { RUNNING_JOB } from '@/test/agentJobs';
import { attemptLog, told } from '@/test/trajectories';
import { turnRows } from '../../adapt/turnRows';
import type { ToolUseEvent } from '../../types';
import { callFailed } from '../callOutcome';
import { readStep } from './stepReading';

const t: Translator = (key, vars) => translate('en', key, vars);
const DONE: AgentJobApi = { ...RUNNING_JOB, state: 'succeeded', current_attempt_id: 1 };
const STOPPED: AgentJobApi = { ...DONE, state: 'cancelled', cancel_requested: true };

type Fields = Partial<ToldSpan>;

/** The row of one call: `use` is what it was made with, and `result` what it came to, if it did. */
function call(use: Fields, result?: Fields, job: AgentJobApi = DONE): ToolUseEvent {
  const end: Fields = result ? { duration_ms: 1000, ...result } : { state: 'open' };
  const status = job.state === 'running' ? 'running' : 'ended';
  const rows = turnRows([attemptLog([told('tool', { ...use, ...end })], { status })], job);
  const [event] = rows;
  if (event?.kind !== 'tool_use' || rows.length !== 1) throw new Error('Not one call');
  return event;
}

const read = (use: Fields, result?: Fields, job?: AgentJobApi) =>
  readStep([call(use, result, job)], t);

const structured = (structured_output: unknown): Fields => ({ data: { structured_output } });
const CUT: Fields = { facts: { output_truncated: true } };
/** What a call that started a background command says, and its span goes on with the command. */
const IN_BACKGROUND: Fields = {
  output: 'Command running in background with ID: b1.',
  state: 'open',
  facts: { returned_ms: 1000 },
  ...structured({ stdout: '', backgroundTaskId: 'b1' }),
};

/** A Claude Code command that ended with `output`. */
const bash = (output: string, fields: Fields = {}) =>
  read({ name: 'Bash', input: { command: 'run' } }, { output, ...fields });
const failedBash = (output: string) => bash(`Exit code 1\n${output}`, { state: 'failed' });

const EDIT = { file_path: '/w/a.ts', old_string: 'one\ntwo', new_string: 'one\n2\nthree' };
const editCall = (result?: Fields, job?: AgentJobApi) =>
  call({ name: 'Edit', input: EDIT }, result, job);
const EDITED: Fields = { output: 'The file /w/a.ts has been updated successfully.' };

describe('what a command did', () => {
  it('is its own description, with the command in the summary', () => {
    expect(
      read(
        { name: 'Bash', input: { command: 'pytest -v', description: 'Run pytest suite' } },
        { output: 'ok' },
      ),
    ).toEqual({
      title: 'Run pytest suite',
      result: 'ok',
      failed: false,
      running: false,
      icon: 'command',
      summary: 'Bash: pytest -v',
      durationMs: 1000,
    });
  });

  it('is the first line of the command without one, shortened', () => {
    const title = (input: unknown, name = 'Bash') => read({ name, input }).title;
    expect(title({ command: '\npython3 - <<EOF\nprint(1)\nEOF' })).toBe('Run python3 - <<EOF');
    // Codex: the command item's input is the command line, in the shell it runs.
    expect(title("/bin/bash -lc 'cargo test'", 'commandExecution')).toBe('Run cargo test');
    // pi, and OpenCode and Kilo.
    expect(title({ command: 'ls' }, 'bash')).toBe('Run ls');
    const long = title({ command: `echo ${'x'.repeat(5000)}` });
    expect(long).toHaveLength(100);
    expect(long).toMatch(/x…$/);
  });

  it('is an ACP agent’s own title, unless that is only a name or the command', () => {
    const acp = (name: string) =>
      read({ name, data: { kind: 'execute' }, input: { command: 'pytest -q' } });
    expect(acp('Run the tests')).toMatchObject({ title: 'Run the tests', icon: 'command' });
    expect(acp('`pytest -q`').title).toBe('Run pytest -q');
    expect(acp('execute').title).toBe('Run pytest -q');
  });
});

describe('how a command came out', () => {
  it.each([
    ['==== 5 failed, 1 passed in 0.40s ====', '5 failed, 1 passed'],
    ['7 passed, 2 warnings in 61.20s (0:01:01)', '7 passed, 2 warnings'],
    [
      ' Test Files  1 failed | 2 passed (3)\n      Tests  1 failed | 8 passed (9)\n   Duration  1s',
      '1 failed, 8 passed',
    ],
    [
      'Tests:       1 failed, 8 passed, 9 total\nTime:        1.2 s\nRan all test suites.',
      '1 failed, 8 passed',
    ],
    [
      'test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured\n\ntest result: ok. 4 passed; 0 failed; 1 ignored; 0 measured',
      '7 passed',
    ],
    [
      '--- PASS: TestA (0.00s)\n    --- PASS: TestA/sub (0.00s)\nPASS\nok  \tx.org/a\t0.01s',
      '1 passed',
    ],
    [
      '--- PASS: TestA (0.00s)\n--- FAIL: TestB (0.00s)\nFAIL\nFAIL\tx.org/a\t0.01s\nFAIL',
      '1 failed, 1 passed',
    ],
  ])('reads the test runner’s summary in %j', (output, result) => {
    expect(bash(output).result).toBe(result);
  });

  it('is its last line with a word in it', () => {
    expect(bash('Python 3.11.2\npip 23.0.1\n}\n\n').result).toBe('pip 23.0.1');
    expect(bash('\u001b[32mdone\u001b[0m\n────').result).toBe('done');
    expect(bash('10%\r50%\r100%').result).toBe('100%');
    // The line an echoed exit code follows says more than the code.
    expect(bash('cat: x: No such file or directory\nEXIT_CODE=1')).toMatchObject({
      result: 'cat: x: No such file or directory',
      failed: false,
    });
    expect(bash('EXIT_CODE=0').result).toBe('EXIT_CODE=0');
  });

  it('is nothing when the command printed nothing', () => {
    expect(bash('(Bash completed with no output)')).not.toHaveProperty('result');
    expect(bash('')).not.toHaveProperty('result');
  });

  it('is not the last line of a part of the output', () => {
    // Codex, pi and ACP results keep 4,000 characters, and nothing marks the cut.
    const cut = `${'a line\n'.repeat(600)}`.slice(0, 4000);
    expect(bash(cut)).not.toHaveProperty('result');
    expect(bash('first\nsecond', CUT)).not.toHaveProperty('result');
    expect(
      bash('<persisted-output>\nOutput too large (37KB).\nPreview:\nfoo\n</persisted-output>'),
    ).not.toHaveProperty('result');
  });

  it('says that a command was started in the background', () => {
    expect(read({ name: 'Bash', input: { command: 'sleep 90' } }, IN_BACKGROUND).result).toBe(
      'Started in the background',
    );
  });

  it.each([
    ['completed', 'done', 'Finished in the background', false],
    ['failed', 'failed', 'Failed in the background', true],
    ['stopped', 'stopped', 'Stopped in the background', false],
    ['killed', 'stopped', 'Stopped in the background', false],
  ] as const)(
    'says how a background command recorded as %s ended',
    (status, state, result, failed) => {
      const use = { name: 'Bash', input: { command: 'sleep 90' } };
      const facts = { returned_ms: 1000, status };
      expect(read(use, { ...IN_BACKGROUND, state, facts })).toMatchObject({
        result,
        failed,
        running: false,
      });
    },
  );

  it('reads each runtime’s own shape', () => {
    // pi stores content blocks as JSON.
    const blocks = (text: string) => JSON.stringify([{ type: 'text', text }]);
    expect(
      read({ name: 'bash', input: { command: 'pwd' } }, { output: blocks('/workspace\n') }).result,
    ).toBe('/workspace');
    expect(
      read(
        { name: 'bash', input: { command: 'false' } },
        { output: blocks('(no output)\n\nCommand exited with code 3'), state: 'failed' },
      ),
    ).toMatchObject({ result: 'Exit code 3', failed: true });
    // Codex records the exit code apart.
    const codex = { name: 'commandExecution', input: "/bin/bash -lc 'rg x'" };
    expect(read(codex, { state: 'failed', facts: { exit_code: 2 } })).toMatchObject({
      result: 'Exit code 2',
      failed: true,
    });
    expect(read(codex, { output: 'a.py\n', facts: { exit_code: 0 } }).result).toBe('a.py');
    // OpenCode and Kilo add their own notes in tags.
    expect(
      read(
        { name: 'bash', input: { command: 'sleep 9' } },
        {
          output: 'tick\n\n<bash_metadata>\nterminated after 5 ms\n</bash_metadata>',
        },
      ).result,
    ).toBe('terminated after 5 ms');
  });
});

describe('a total the record cannot prove', () => {
  const CARGO = 'test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured\n';
  const PYTEST = '==== 5 failed, 1 passed in 0.40s ====\n';
  const GO = '--- PASS: TestA (0.00s)\nok  \tx.org/a\t0.01s\n';
  const cut = (start: string) => start + 'x'.repeat(4000 - start.length);

  it.each([CARGO, PYTEST, GO])('is left out of a cut output starting with %j', (start) => {
    expect(bash(cut(start))).not.toHaveProperty('result');
    expect(bash(start, CUT)).not.toHaveProperty('result');
    expect(bash(cut(`Exit code 101\n${start}`), { state: 'failed' }).result).toBe('Exit code 101');
  });

  it('is not summed over lines the tool itself left out', () => {
    expect(bash(`${CARGO}... [120 lines truncated] ...\n${CARGO}`).result).not.toBe('6 passed');
    expect(bash(`${CARGO}\n... [120 lines truncated] ...`)).not.toHaveProperty('result');
  });

  it('still gives the reason a cut output states', () => {
    expect(bash(cut('Exit code 1\nerror: no space left\n'), { state: 'failed' }).result).toBe(
      'error: no space left',
    );
  });
});

describe('why a command failed', () => {
  it.each([
    [
      'hint: See PEP 668.\n/usr/bin/python3: No module named pytest',
      '/usr/bin/python3: No module named pytest',
    ],
    [
      'error: externally-managed-environment\n\n× More\nhint: See PEP 668.',
      'error: externally-managed-environment',
    ],
    ['cat: a.txt: No such file or directory\nafter', 'cat: a.txt: No such file or directory'],
    ['/bin/bash: line 1: foo: command not found', '/bin/bash: line 1: foo: command not found'],
    [
      'Traceback (most recent call last):\n  File "a.py", line 1, in <module>\nKeyError: \'x\'',
      "KeyError: 'x'",
    ],
    [
      'src/a.ts(1,2): error TS2322: Not assignable.\nnpm error code 2',
      'src/a.ts(1,2): error TS2322: Not assignable.',
    ],
    [
      'a.c:3:5: error: expected ;\nmake: *** [Makefile:2: all] Error 1',
      'a.c:3:5: error: expected ;',
    ],
    [
      'error[E0382]: borrow of moved value\nerror: could not compile',
      'error[E0382]: borrow of moved value',
    ],
    ['✖ 2 problems (2 errors, 0 warnings)', '✖ 2 problems (2 errors, 0 warnings)'],
    ['==== 5 failed, 1 passed in 0.40s ====', '5 failed, 1 passed'],
    // The tests passed, so something after them failed.
    ['7 passed in 0.40s\nmypy: error: no such option', 'mypy: error: no such option'],
    ['Found 0 errors\nwould reformat a.py', 'would reformat a.py'],
    [
      'FAIL Required test coverage of 80% not reached. Total coverage: 75.00%\n==== 10 passed, 1 xfailed in 1.20s ====',
      'FAIL Required test coverage of 80% not reached. Total coverage: 75.00%',
    ],
    ['==== 9 passed, 1 xfailed, 1 error in 1.20s ====', '9 passed, 1 xfailed, 1 error'],
    // A passing summary is no reason.
    ['==== 10 passed, 1 xfailed in 1.20s ====', 'Exit code 1'],
    ['', 'Exit code 1'],
    ['hint: try again', 'Exit code 1'],
  ])('reads it from %j', (output, result) => {
    expect(failedBash(output)).toMatchObject({ result, failed: true, running: false });
  });

  it('reads the runtime’s refusal without its tag', () => {
    expect(
      bash(
        '<tool_use_error>Blocked: standalone sleep 90.\nRun it in the background.</tool_use_error>',
        {
          state: 'failed',
        },
      ),
    ).toMatchObject({ result: 'Blocked: standalone sleep 90.', failed: true });
  });

  it('says only that the call failed when nothing else is recorded', () => {
    expect(bash('', { state: 'failed' })).toMatchObject({ result: 'Call failed', failed: true });
  });
});

describe('files', () => {
  it('counts the lines a read returned, in each format', () => {
    const lines = (use: Fields, output: string, more: Fields = {}) =>
      read(use, { output, ...more });
    const claude = { name: 'Read', input: { file_path: '/w/src/app.ts' } };
    expect(
      lines(claude, '     1→a\n     2→\n<system-reminder>\n1: no\n</system-reminder>'),
    ).toMatchObject({
      title: 'Read app.ts',
      result: '2 lines',
      icon: 'read',
      summary: 'Read: /w/src/app.ts',
    });
    const file = { filePath: '/w/src/app.ts', content: 'a', numLines: 1, startLine: 1 };
    expect(lines(claude, '1\ta', structured({ type: 'text', file })).result).toBe('1 line');
    expect(lines(claude, '[]', structured({ type: 'image', file: {} }))).not.toHaveProperty(
      'result',
    );
    // OpenCode and Kilo.
    expect(
      lines(
        { name: 'read', input: { filePath: '/w/a.ts' } },
        '<path>/w/a.ts</path>\n<type>file</type>\n<content>\n1: a\n2: b\n3: \n\n(End of file - total 3 lines)\n</content>',
      ).result,
    ).toBe('3 lines');
    // pi returns the file's own text, in content blocks.
    const text = 'a\nb\n\n[8 more lines in file. Use offset=3 to continue.]';
    expect(
      lines({ name: 'read', input: { path: 'a.ts' } }, JSON.stringify([{ type: 'text', text }]))
        .result,
    ).toBe('2 lines');
    // An ACP agent's result has no known format.
    expect(
      lines({ name: 'Read a file', data: { kind: 'read' }, input: { path: '/w/a.ts' } }, 'a\nb'),
    ).toMatchObject({ title: 'Read a.ts', icon: 'read' });
    expect(
      lines({ name: 'Read a file', data: { kind: 'read' }, input: { path: '/w/a.ts' } }, 'a\nb'),
    ).not.toHaveProperty('result');
  });

  it('says a file was created only where the record says it was new', () => {
    const write = { name: 'Write', input: { file_path: '/w/n.md', content: 'a\nb\n' } };
    const done = { output: 'Done' };
    expect(read(write, { ...done, ...structured({ type: 'create' }) })).toMatchObject({
      title: 'Create n.md',
      result: '+2',
      icon: 'file',
    });
    expect(read(write, { ...done, ...structured({ type: 'update' }) }).title).toBe('Write n.md');
    expect(read(write, { ...done, output: 'File created successfully at: /w/n.md' }).title).toBe(
      'Create n.md',
    );
    expect(read({ name: 'write', input: { path: 'n.md', content: 'a' } }, done).title).toBe(
      'Write n.md',
    );
  });

  it('counts what an edit added and removed', () => {
    expect(readStep([editCall(EDITED)], t)).toMatchObject({ title: 'Edit a.ts', result: '+2 −1' });
    const edit = (old_string: string, new_string: string) =>
      read({ name: 'Edit', input: { file_path: 'a', old_string, new_string } }, EDITED).result;
    expect(edit('a', 'a\nb')).toBe('+1');
    expect(edit('a\nb', 'a')).toBe('−1');
  });

  it('reads a patch as the files it changes', () => {
    const patch = (patchText: string) =>
      read({ name: 'apply_patch', input: { patchText } }, { output: 'Success' });
    expect(patch('*** Begin Patch\n*** Add File: src/n.ts\n+a\n+b\n*** End Patch')).toMatchObject({
      title: 'Create n.ts',
      result: '+2',
      icon: 'file',
    });
    expect(
      patch(
        '*** Begin Patch\n*** Update File: a.ts\n@@\n-x\n+y\n*** Delete File: b.ts\n*** End Patch',
      ),
    ).toMatchObject({ title: 'Edit a.ts, b.ts', result: '+1 −1' });
  });

  it('reads a change by Codex the same way', () => {
    const changed = (...changes: unknown[]) =>
      read({ name: 'fileChange', input: { changes } }, { output: { status: 'completed' } });
    const edited = {
      path: '/workspace/a.ts',
      kind: { type: 'update', move_path: null },
      diff: '--- a.ts\n+++ a.ts\n@@ -1,2 +1,3 @@\n one\n--- two\n+2\n+three\n',
    };
    const added = { path: '/workspace/n.ts', kind: { type: 'add' }, diff: 'a\nb\n' };
    const deleted = { path: '/workspace/b.ts', kind: { type: 'delete' }, diff: 'gone\n' };
    expect(changed(edited)).toMatchObject({
      title: 'Edit a.ts',
      result: '+2 −1',
      icon: 'edit',
      summary: 'fileChange: /workspace/a.ts',
    });
    expect(changed(added)).toMatchObject({ title: 'Create n.ts', result: '+2' });
    expect(changed(deleted)).toMatchObject({ title: 'Delete b.ts', result: '−1' });
    expect(changed(edited, added)).toMatchObject({ title: 'Edit a.ts, n.ts', result: '+4 −1' });
  });

  it('gives the reason an edit failed, in place of its lines', () => {
    const refused: Fields = {
      output: '<tool_use_error>String to replace not found in file.\nString: x</tool_use_error>',
      state: 'failed',
    };
    expect(readStep([editCall(refused)], t)).toMatchObject({
      result: 'String to replace not found in file.',
      failed: true,
    });
  });
});

describe('several edits of one file', () => {
  const failed: Fields = { output: 'String not found.', state: 'failed' };

  it('is one step with a count and the sum of the times', () => {
    expect(readStep([editCall(EDITED), editCall(EDITED)], t)).toEqual({
      title: 'Edit a.ts',
      result: '2 edits',
      failed: false,
      running: false,
      icon: 'edit',
      summary: 'Edit: /w/a.ts',
      durationMs: 2000,
    });
  });

  it('fails when any edit failed, and says why', () => {
    expect(readStep([editCall(EDITED), editCall(failed)], t)).toMatchObject({
      result: '2 edits, 1 failed: String not found.',
      failed: true,
    });
  });

  it('gives no sum while an edit runs, and counts only the edits made', () => {
    const waiting = readStep([editCall(EDITED), editCall(undefined, RUNNING_JOB)], t);
    expect(waiting).toMatchObject({ result: 'Running', running: true });
    expect(waiting).not.toHaveProperty('durationMs');
    expect(readStep([editCall(EDITED), editCall(undefined, STOPPED)], t)).toMatchObject({
      result: '1 edit · Stopped by you',
      failed: false,
    });
  });
});

describe('other tools', () => {
  it('reads a question to the owner as what was asked and answered', () => {
    const ask = (...asked: string[]) => ({
      name: 'AskUserQuestion',
      input: { questions: asked.map((question) => ({ question, options: [{ label: 'Yes' }] })) },
    });
    const said = (output: string) => ({ output });
    expect(read(ask('Go on?'), said('User has answered: "Go on?"="Yes".'))).toMatchObject({
      title: 'Ask “Go on?”',
      result: 'Yes',
      icon: 'question',
    });
    expect(read(ask('Go on?', 'How?'), said('"Go on?"="Yes", "How?"="Slowly"'))).toMatchObject({
      title: 'Ask 2 questions',
      result: 'Yes, Slowly',
    });
    // Without an answer to read, the row says what the call returned.
    expect(read(ask('Go on?'), said('The user is away.')).result).toBe('The user is away.');
    expect(read(ask('Go on?'), undefined, RUNNING_JOB).running).toBe(true);
  });

  it('names a search and what it found', () => {
    const grep = { name: 'Grep', input: { pattern: 'TODO', path: 'src' } };
    expect(read(grep, { output: 'Found 3 files\na\nb\nc' })).toMatchObject({
      title: 'Search for TODO',
      result: 'Found 3 files',
      icon: 'search',
      summary: 'Grep: TODO in src',
    });
    const found = (value: unknown) =>
      read(grep, { output: 'a.ts:1:x', ...structured(value) }).result;
    expect(found({ mode: 'content', numFiles: 0, numLines: 1 })).toBe('1 line');
    expect(found({ mode: 'files_with_matches', numFiles: 2 })).toBe('2 files');
    expect(found({})).toBeUndefined();
  });

  it('does not give the part of a search that came back as all it found', () => {
    const found = (name: string, value: unknown, output = 'a.ts') =>
      read({ name, input: { pattern: 'x' } }, { output, ...structured(value) }).result;
    expect(found('Glob', { numFiles: 100, truncated: true })).toBe('First 100 files');
    expect(found('Glob', { numFiles: 100, truncated: false })).toBe('100 files');
    const files = { mode: 'files_with_matches', numFiles: 250, appliedLimit: 250 };
    expect(found('Grep', files)).toBe('First 250 files');
    expect(found('Grep', { ...files, numFiles: 3 })).toBe('3 files');
    expect(found('Grep', { mode: 'content', numLines: 250, appliedLimit: 250 })).toBe(
      'First 250 lines',
    );
    expect(found('Grep', { ...files, numFiles: 1, appliedLimit: 1 })).toBe('First file');
    // After an offset they are not the first ones.
    expect(found('Grep', { ...files, appliedOffset: 50 })).toBeUndefined();
    // OpenCode says so in the text.
    const text = 'Found 100 matches\na.ts:\n\n(Results are truncated. Use a narrower pattern.)';
    expect(found('grep', {}, text)).toBe('First 100 results');
  });

  it('names a web page and a web search', () => {
    expect(
      read(
        { name: 'WebFetch', input: { url: 'https://docs.python.org/3/', prompt: 'x' } },
        { output: '# Python 3 docs\n\nWelcome' },
      ),
    ).toMatchObject({ title: 'Fetch docs.python.org/3', result: 'Python 3 docs', icon: 'web' });
    const search = read(
      { name: 'WebSearch', input: { query: 'pep 668' } },
      { output: 'Web search results for query: "pep 668"\n\nLinks: []' },
    );
    expect(search.title).toBe('Search the web for pep 668');
    expect(search).not.toHaveProperty('result');
  });

  it.each([
    [{ name: 'mcp__linear__get_issue' }, 'linear · get_issue'],
    [{ name: 'mcp__session__linear__get_issue' }, 'linear · get_issue'],
    [{ name: 'session_linear__get_issue', facts: { server: 'session' } }, 'linear · get_issue'],
    [{ name: 'session__linear__get_issue', facts: { server: 'session' } }, 'linear · get_issue'],
    [{ name: 'linear__get_issue', facts: { server: 'session' } }, 'linear · get_issue'],
    [{ name: 'task', facts: { server: 'linear' } }, 'linear · task'],
  ])('names the server and tool of %j', (use, title) => {
    expect(read({ ...use, input: {} })).toMatchObject({ title, icon: 'mcp' });
  });

  it('reads an MCP result’s text and never its JSON', () => {
    const result = (content: unknown) =>
      read({ name: 'get', facts: { server: 's' }, input: {} }, { output: JSON.stringify(content) })
        .result;
    expect(result({ content: [{ type: 'text', text: 'Issue 4\nOpen' }] })).toBe('Issue 4');
    expect(result({ content: [{ type: 'text', text: '{"id":4}' }] })).toBeUndefined();
    expect(result({ id: 4 })).toBeUndefined();
  });

  it('names a delegation by its description or its kind', () => {
    const agent = { name: 'Agent', input: { description: 'Audit the API', prompt: 'x' } };
    expect(read(agent, { output: 'All good.' })).toMatchObject({
      title: 'Audit the API',
      result: 'All good.',
      icon: 'subagent',
    });
    expect(
      read(agent, {
        output: 'Async agent launched successfully.',
        ...structured({ status: 'async_launched' }),
      }).result,
    ).toBe('Started in the background');
    expect(read({ name: 'spawn_agent', input: { message: 'x' } }).title).toBe('Start subagent');
  });

  it('keeps the recorded words of a tool it does not know', () => {
    expect(read({ name: 'Mystery', input: { a: 1 } }).title).toBe('Mystery');
    expect(read({ name: 'Mystery', input: { description: 'Do it' } }).title).toBe('Do it');
    expect(read({ name: 'Looking at the plan', data: { kind: 'think' }, input: {} })).toMatchObject(
      {
        title: 'Looking at the plan',
        icon: 'other',
      },
    );
    expect(read({ name: 'ls', input: { path: '/w/src' } }).title).toBe('List src');
  });
});

describe('a call with no result of its own', () => {
  const NOTICE = "The user doesn't want to proceed with this tool use.";
  const use = { name: 'Bash', input: { command: 'npm test' } };
  const cancelled: Fields = {
    output: NOTICE,
    state: 'stopped',
    facts: { status: 'cancelled' },
    data: { is_error: true },
  };

  it.each([
    ['Running', call(use, undefined, RUNNING_JOB)],
    ['Stopped by you', call(use, undefined, STOPPED)],
    ['Stopped by you', call(use, cancelled, STOPPED)],
    ['Cancelled', call(use, cancelled)],
    ['Cancelled', call(use, { output: 'partial', state: 'stopped' })],
    ['Skipped', call(use, { output: 'No changes', facts: { status: 'skipped' } })],
    ['Result not recorded', call(use)],
  ])('says %s, and is not a failure', (result, event) => {
    expect(readStep([event], t)).toMatchObject({
      result,
      failed: false,
      running: result === 'Running',
    });
    expect(callFailed(event)).toBe(false);
  });
});

describe('reading a transcript again', () => {
  afterEach(() => vi.restoreAllMocks());

  it('reads a call once for each translator', async () => {
    const event = editCall(undefined, RUNNING_JOB);
    const spoken = vi.fn(t);
    const first = readStep([event], spoken);
    const words = spoken.mock.calls.length;
    expect(readStep([event], spoken)).toBe(first);
    expect(spoken).toHaveBeenCalledTimes(words);

    await loadDictionary('zh-CN');
    const chinese: Translator = (key, vars) => translate('zh-CN', key, vars);
    expect(readStep([event], chinese)).toMatchObject({ title: '编辑 a.ts', result: '运行中' });
    expect(readStep([event], t)).toMatchObject({ title: 'Edit a.ts', result: 'Running' });
  });

  it('counts tests in the reader’s language, and quotes a runner’s own line', async () => {
    await loadDictionary('zh-CN');
    const chinese: Translator = (key, vars) => translate('zh-CN', key, vars);
    const result = (output: string) =>
      readStep([call({ name: 'Bash', input: { command: 'x' } }, { output })], chinese).result;
    expect(result('test result: ok. 3 passed; 0 failed; 0 ignored')).toBe('3 个通过');
    expect(result('test result: FAILED. 0 passed; 2 failed; 0 ignored')).toBe('2 个失败');
    expect(result('test result: FAILED. 3 passed; 2 failed; 0 ignored')).toBe('2 个失败，3 个通过');
    expect(result('5 failed, 1 passed in 0.40s')).toBe('5 failed, 1 passed');
  });

  it('calls the Trajectory tab by its name in Chinese', async () => {
    await loadDictionary('zh-CN');
    const tab = translate('zh-CN', 'jobPage.view.trajectory');
    expect(translate('zh-CN', 'step.inTrajectory')).toContain(tab);
    expect(translate('zh-CN', 'step.inTrajectoryOf')).toContain(tab);
  });
});
