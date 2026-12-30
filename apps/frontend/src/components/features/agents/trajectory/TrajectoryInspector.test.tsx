// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { LOCALE_STORAGE_KEY } from '@/lib/i18n/locales';
import { loadDictionary } from '@/lib/i18n/translate';
import type { AttemptLog, ToldSpan } from '@/lib/api/agents/spans';
import {
  answer,
  attemptLog,
  call,
  happened,
  ownerMessage,
  text,
  thinking,
} from '@/test/trajectories';
import { InspectorHarness } from '@/test/trajectoryHarness';

import type { StepTab } from './trajectoryInspectorTabs';

afterEach(cleanup);

type Shown = Partial<Parameters<typeof InspectorHarness>[0]>;

/** Opens the step of span `no` of the attempt. */
function inspect(attempt: AttemptLog, no: number, tab: StepTab = 'summary', shown: Shown = {}) {
  const selection = { kind: 'step', stepKey: `${attempt.attempt_id}:${no}`, tab } as const;
  return render(<InspectorHarness attempts={[attempt]} selection={selection} {...shown} />);
}

const AT = '2026-08-19T10:00:00.000Z';
const turn = (...[spans, fields]: Parameters<typeof attemptLog>) =>
  attemptLog(spans, { turn_no: 7, ...fields });
/** A turn with one call. */
const calling = (fields: Partial<ToldSpan>, attempt: Partial<AttemptLog> = {}) =>
  turn([call('Bash', { command: 'pytest -q' }, '2 passed', fields)], attempt);

/** An answer that called a tool: the call is span 3. */
const TESTED = turn(
  answer(
    1,
    [
      thinking('checking the tree'),
      call('Bash', { command: 'pytest -q' }, '2 passed', {
        started_at: AT,
        duration_ms: 2000,
        facts: { exit_code: 0 },
      }),
      text('the tests pass'),
    ],
    { response_id: 'msg_1', output_tokens: 120 },
  ),
);

const tabs = () => screen.getAllByRole('tab').map((tab) => tab.textContent);
const fact = (name: string) => screen.getByText(name, { selector: 'dt' }).nextElementSibling;
const section = (title: string) =>
  screen.getByRole('heading', { level: 4, name: title }).closest('section') as HTMLElement;

describe('an assistant message', () => {
  it('has exactly Summary, Preview and Raw, with its recorded usage rather than the turn total', () => {
    inspect(TESTED, 1);

    expect(tabs()).toEqual(['Summary', 'Preview', 'Raw']);
    expect(screen.getByText('Assistant · Run 7 · Step 1')).toBeInTheDocument();
    expect(fact('Output tokens')).toHaveTextContent(/^120$/);
    expect(fact('Source')).toHaveTextContent('msg_1');
    expect(screen.getByText('1 recorded thinking block')).toBeInTheDocument();
  });

  it('keeps unrecorded usage empty rather than zero', () => {
    inspect(turn([text('no usage here')]), 1);

    expect(fact('Output tokens')).toHaveTextContent('Not recorded');
    expect(screen.queryByText('Request timing')).not.toBeInTheDocument();
    expect(screen.queryByText('Reasoning tokens')).not.toBeInTheDocument();
  });

  it('shows its reasoning, words and calls in Preview, and opens a call from there', () => {
    inspect(TESTED, 1);
    fireEvent.click(within(section('Preview')).getByRole('button', { name: 'Open tab' }));

    expect(screen.getByRole('tab', { name: 'Preview' })).toHaveFocus();
    expect(screen.getByText('Thinking (recorded)').closest('details')).toHaveTextContent(
      'checking the tree',
    );
    expect(screen.getByText('the tests pass')).toBeInTheDocument();
    fireEvent.click(within(section('Tool calls')).getByRole('button', { name: /Bash.*pytest -q/ }));
    expect(screen.getByText('Tool · Run 7 · Step 2')).toBeInTheDocument();
  });
});

it('shows what the owner sent as it was typed', () => {
  const { container } = inspect(turn([ownerMessage('Fix __init__.py\n- 2*3*4 &amp;')]), 1);
  expect(container.querySelector('strong, em, li')).toBeNull();
  expect(screen.getByText(/__init__\.py/).textContent).toBe('Fix __init__.py\n- 2*3*4 &amp;');
});

describe('a tool call', () => {
  it('has exactly Summary, Payload, Result and Timing, and jumps from each summary section to its tab', () => {
    inspect(TESTED, 3);

    expect(tabs()).toEqual(['Summary', 'Payload', 'Result', 'Timing']);
    expect(screen.getByText('Tool · Run 7 · Step 2')).toBeInTheDocument();
    expect(fact('Status')).toHaveTextContent('Completed');
    expect(screen.getByText(/pytest -q/)).toBeInTheDocument();
    expect(screen.queryByRole('heading', { level: 4, name: 'Payload' })).toBeNull();

    fireEvent.click(within(section('Result')).getByRole('button', { name: 'Open tab' }));

    const result = screen.getByRole('tab', { name: 'Result' });
    expect(result).toHaveAttribute('aria-selected', 'true');
    // The pressed button went with its panel.
    expect(result).toHaveFocus();
  });

  it('previews the arguments of a call it does not read', () => {
    inspect(turn(answer(1, [call('Grep', { pattern: 'TODO' }, null)])), 2);
    expect(within(section('Payload')).getByText(/TODO/)).toBeInTheDocument();
  });

  it('jumps from Hierarchy to the assistant message that issued the call', () => {
    inspect(TESTED, 3);
    fireEvent.click(screen.getByRole('button', { name: 'Assistant message ›' }));
    expect(screen.getByText('Assistant · Run 7 · Step 1')).toBeInTheDocument();
  });

  it('refuses to invent a hierarchy when no parent identity was recorded', () => {
    inspect(turn([text('before'), call('Read', { file: 'a.ts' }, null)]), 2);

    expect(fact('Hierarchy')).toHaveTextContent('Not recorded');
    expect(screen.queryByRole('button', { name: 'Assistant message ›' })).toBeNull();
  });

  it('keeps the arguments preview when the reading leaves an argument out', () => {
    const input = { command: 'pytest', timeout: 600000, run_in_background: true };
    inspect(turn([call('Bash', input, null)]), 1);
    expect(within(section('Payload')).getByText(/run_in_background/)).toBeInTheDocument();
  });

  it('keeps the arguments preview for a task call it found no tasks in', () => {
    inspect(turn([call('TodoWrite', { todos: 'not a list' }, null)]), 1);
    expect(section('Payload')).toBeInTheDocument();
  });

  it('marks a failed call and shows the exit code with its result', () => {
    inspect(calling({ output: '1 failed', state: 'failed', facts: { exit_code: 1 } }), 1);
    expect(fact('Status')).toHaveTextContent('Failed');

    fireEvent.click(screen.getByRole('tab', { name: 'Result' }));

    expect(screen.getByText('1 failed')).toBeInTheDocument();
    expect(fact('Exit code')).toHaveTextContent(/^1$/);
  });

  it('says an empty result is empty rather than missing', () => {
    inspect(calling({ output: null }), 1, 'result');
    expect(screen.getByText('Tool completed with no output.')).toBeInTheDocument();
  });

  it('says of its arguments and its result, each on its own, that they were cut', () => {
    const cut = /Truncated by the platform/;
    inspect(calling({ facts: { output_truncated: true } }), 1, 'result');
    expect(screen.getByText(cut)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Payload' }));
    expect(screen.queryByText(cut)).toBeNull();
    cleanup();

    inspect(calling({ facts: { input_truncated: true } }), 1, 'payload');
    expect(screen.getByText(cut)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Result' }));
    expect(screen.queryByText(cut)).toBeNull();
  });

  it('shows what a running call has printed so far', () => {
    inspect(calling({ state: 'open', output: 'collected 3' }, { status: 'running' }), 1, 'result');

    expect(screen.getByRole('group', { name: 'Output so far' })).toHaveTextContent('collected 3');
    expect(screen.queryByText(/has ended without storing a result/)).toBeNull();
  });

  it('tells a call that never came back from one that was cancelled while its attempt went on', () => {
    const ended = /The attempt that issued this call has ended/;
    inspect(calling({ state: 'open', output: null }), 1, 'result');
    expect(screen.getByText('Result was not recorded.')).toBeInTheDocument();
    expect(screen.getByText(ended)).toBeInTheDocument();
    cleanup();

    inspect(calling({ state: 'stopped', output: null }, { status: 'running' }), 1, 'result');
    expect(screen.getByText('Result was not recorded.')).toBeInTheDocument();
    expect(screen.queryByText(ended)).toBeNull();
  });

  it.each([
    ['a list', ['a.ts', { line: 3 }]],
    ['an object', { error: { code: 'ENOENT' }, tried: ['a.ts'] }],
    ['nothing', null],
    ['no words', ''],
    ['false', false],
  ])('shows arguments and a result that are %s as they were recorded', (_name, value) => {
    inspect(turn([call('mcp__files__stat', value, value)]), 1);
    for (const tab of ['Summary', 'Payload', 'Result', 'Timing']) {
      fireEvent.click(screen.getByRole('tab', { name: tab }));
      expect(document.body).not.toHaveTextContent('[object Object]');
      expect(document.body).not.toHaveTextContent('undefined');
    }

    fireEvent.click(screen.getByRole('tab', { name: 'Payload' }));
    const said = value === null ? 'Payload was not recorded.' : 'Nothing was recorded.';
    if (value === null || value === '') expect(screen.getByText(said)).toBeInTheDocument();
    else {
      const shown = screen.getByRole('group', { name: 'Arguments' }).textContent!;
      expect(JSON.parse(shown)).toEqual(value);
      fireEvent.click(screen.getByRole('tab', { name: 'Result' }));
      expect(screen.getByRole('group', { name: 'Result' })).toHaveTextContent(
        shown.replace(/\s+/g, ' '),
      );
    }
  });
});

describe('the timing of a call', () => {
  const timed = (fields: Partial<ToldSpan>) =>
    inspect(calling({ started_at: AT, ...fields }), 1, 'timing');

  it('is what the sandbox measured, beside the time between the call and its result', () => {
    timed({ clock: 'exact', duration_ms: 350, facts: { read_ms: 2000 } });

    expect(fact('Duration')).toHaveTextContent(/^350ms$/);
    const callToResult = screen.getByText('Call to result', { selector: 'dt' });
    expect(callToResult.nextSibling).toHaveTextContent(/^2s$/);
    expect(fact('Started')).not.toHaveTextContent('Not recorded');
    expect(fact('Finished')).toBeInTheDocument();
    expect(fact('Timing source')).toHaveTextContent('Tool execution hooks');
    fireEvent.click(screen.getByRole('button', { name: 'About Timing source' }));
    expect(screen.getByRole('dialog', { name: 'About Timing source' })).toHaveTextContent(
      'Measured by sandbox hooks around the call.',
    );
  });

  it('is the time between the two as they were read, where nothing measured it', () => {
    timed({ duration_ms: 2000 });

    expect(fact('Duration')).toHaveTextContent(/^2s$/);
    expect(fact('Timing source')).toHaveTextContent('Agent session timestamps');
    expect(screen.queryByText('Call to result')).toBeNull();
  });

  it('says when only the storing of the records was timed', () => {
    timed({ clock: 'stored', duration_ms: 2000 });
    expect(fact('Timing source')).toHaveTextContent('When the records were stored');
  });

  it('ends when a command that goes on in the background came back', () => {
    timed({ state: 'open', facts: { returned_ms: 1200 } });
    expect(fact('Duration')).toHaveTextContent(/^1\.2s$/);
    expect(fact('Finished')).toBeInTheDocument();
  });

  it('says of work without a recorded end that the run left it running', () => {
    timed({ state: 'open', facts: { task_id: 'b1', returned_ms: 1200 } });
    expect(fact('Background work')).toHaveTextContent('Left running');
    expect(screen.queryByText('Background work ended')).toBeNull();
  });

  it('claims nothing where nothing was recorded', () => {
    timed({ started_at: null });

    expect(fact('Started')).toHaveTextContent('Not recorded');
    expect(fact('Duration')).toHaveTextContent('Not recorded');
    expect(fact('Timing source')).toHaveTextContent('Not recorded');
    expect(screen.queryByText('Finished')).toBeNull();
  });
});

describe('a step the list hides or lost', () => {
  it('says when the current search hides it', () => {
    const onClearQuery = vi.fn();
    inspect(TESTED, 3, 'summary', { query: 'nothing-matches-this', onClearQuery });

    fireEvent.click(screen.getByRole('button', { name: 'Clear search' }));

    expect(onClearQuery).toHaveBeenCalled();
  });

  it('says when the list’s filter chip hides it, and only then', () => {
    const onClearFilter = vi.fn();
    const view = inspect(TESTED, 3, 'summary', { filter: 'model', onClearFilter });

    expect(screen.getByRole('note')).toHaveTextContent(
      'This step does not match the Assistant filter. Show all steps',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Show all steps' }));
    expect(onClearFilter).toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Close details' })).toHaveFocus();

    view.unmount();
    inspect(TESTED, 3, 'summary', { filter: 'tools' });
    expect(screen.queryByRole('note')).not.toBeInTheDocument();
  });

  it('says that a step is gone', () => {
    inspect(TESTED, 99);
    expect(screen.getByText('This step is no longer in the stored trajectory.')).toBeVisible();
  });
});

describe('TrajectoryInspector in Chinese', () => {
  // Loaded first: these tests read Chinese synchronously.
  beforeAll(async () => {
    await loadDictionary('zh-CN');
  });

  afterEach(() => localStorage.clear());

  function inspectInChinese(attempt: AttemptLog, no: number, tab: StepTab = 'summary') {
    localStorage.setItem(LOCALE_STORAGE_KEY, 'zh-CN');
    const selection = { kind: 'step', stepKey: `1:${no}`, tab } as const;
    return render(
      <LocaleProvider>
        <InspectorHarness attempts={[attempt]} selection={selection} />
      </LocaleProvider>,
    );
  }

  it('names a tool step, its tabs and its details', async () => {
    inspectInChinese(TESTED, 3);

    const list = await screen.findByRole('tablist', { name: '步骤详情视图' });
    expect(tabs()).toEqual(['摘要', '载荷', '结果', '计时']);
    expect(screen.getByText(/^工具 · 第 7 次运行 · 第 \d+ 步$/)).toBeInTheDocument();
    expect(fact('状态')).toHaveTextContent('已完成');
    expect(screen.getByRole('button', { name: '关闭详情' })).toHaveAttribute(
      'title',
      '关闭详情（Esc）',
    );

    fireEvent.click(within(list).getByRole('tab', { name: '计时' }));
    expect(fact('计时来源')).toHaveTextContent('Agent 会话时间戳');
  });

  it('names a subagent’s steps and the way back to its call', async () => {
    const delegated = turn([
      call('Agent', { description: 'Audit', prompt: 'Look.' }, 'Done'),
      text('Found dead code', { agent: 1 }),
    ]);
    inspectInChinese(delegated, 1);

    const activity = (await screen.findByText('子 Agent 活动')).closest('section')!;
    fireEvent.click(within(activity).getByText('子 Agent 消息'));
    expect(await screen.findByRole('heading', { name: '子 Agent 消息' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Agent · 第 1 步' }));
    expect(await screen.findByRole('heading', { name: 'Agent' })).toBeInTheDocument();
  });

  it('names a call the records left unnamed, and a result of no call', async () => {
    const attempt = turn([
      call('Bash', { x: 1 }, null, { name: null }),
      happened('tool_result', {}, { output: 'stray' }),
    ]);
    const { unmount } = inspectInChinese(attempt, 1, 'timing');
    expect(await screen.findByRole('heading', { name: '工具' })).toBeInTheDocument();
    unmount();

    inspectInChinese(attempt, 2, 'timing');
    expect(await screen.findByRole('heading', { name: '工具结果' })).toBeInTheDocument();
  });
});
