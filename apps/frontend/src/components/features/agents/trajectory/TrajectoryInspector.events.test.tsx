// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AttemptLog } from '@/lib/trajectory/spans';
import { jobRow } from '@/test/agentJobs';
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

const request = vi.fn();
const writeText = vi.fn(async (_text: string) => {});

beforeEach(() => {
  request.mockReset();
  writeText.mockClear();
  vi.stubGlobal('fetch', request);
  vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const JOB = jobRow({
  id: 'ajob_1',
  turn_no: 7,
  state: 'succeeded',
  task_prompt: '**Fix** the build',
  created_at: '2026-08-19T10:00:00.000Z',
});

function inspect(attempt: AttemptLog, stepKey: string, tab: StepTab = 'summary') {
  const selection = { kind: 'step', stepKey, tab } as const;
  render(<InspectorHarness attempts={[attempt]} jobs={[JOB]} selection={selection} />);
}
const turn = (...[spans, fields]: Parameters<typeof attemptLog>) =>
  attemptLog(spans, { turn_no: 7, ...fields });
/** The Summary, or another tab, of a turn's only event. */
function inspectEvent(...event: [...Parameters<typeof happened>]) {
  inspect(turn([happened(...event)]), '1:1');
}

const tabs = () => screen.getAllByRole('tab').map((tab) => tab.textContent);
const fact = (name: string) => screen.getByText(name, { selector: 'dt' }).nextElementSibling;
const box = (name: string) => screen.getByRole('group', { name });
const boxes = () => screen.queryAllByRole('group').map((group) => group.getAttribute('aria-label'));

describe('the Summary of an event', () => {
  it('shows an unknown one readably, with its record and its attempt by their numbers', () => {
    const attempt = turn([text('First.'), happened('mystery', { x: 1 })], {
      attempt_id: 48213,
      attempt_no: 2,
    });
    inspect(attempt, '48213:2');

    expect(tabs()).toEqual(['Summary', 'Raw']);
    expect(screen.getByText('Event · Run 7')).toBeInTheDocument();
    expect(fact('Event type')).toHaveTextContent(/^mystery$/);
    expect(fact('Recorded at')).toHaveTextContent('Not recorded');
    expect(fact('Record')).toHaveTextContent(/^#2$/);
    expect(fact('Attempt')).toHaveTextContent(/^2$/);
    expect(screen.queryByText('48213')).not.toBeInTheDocument();
    expect(JSON.parse(box('Payload').textContent!)).toEqual({ x: 1 });
  });

  it('shows its words, and then what else it said, however deep', () => {
    const data = { attempt: 2, error: { type: 'overloaded', tried: [{ status: 529 }] } };
    inspectEvent('api_retry', data, { output: 'Retrying in 4 s' });

    expect(boxes()).toEqual(['Text', 'Payload']);
    expect(box('Text')).toHaveTextContent('Retrying in 4 s');
    expect(JSON.parse(box('Payload').textContent!)).toEqual(data);
  });

  it('shows words that are no text as they were recorded', () => {
    inspectEvent('error', {}, { state: 'failed', output: { code: 529, reasons: ['busy'] } });

    expect(fact('Status')).toHaveTextContent('Failed');
    expect(boxes()).toEqual(['Text']);
    expect(JSON.parse(box('Text').textContent!)).toEqual({ code: 529, reasons: ['busy'] });
  });

  it('says that nothing else was recorded, or that it was cut', () => {
    inspectEvent('turn_started');
    expect(screen.getByText('Nothing was recorded.')).toBeInTheDocument();
    cleanup();
    inspectEvent('runtime_log', {}, { output: 'a line', facts: { output_truncated: true } });
    expect(screen.getByText('Truncated by the platform.')).toBeInTheDocument();
  });
});

describe('a message of the owner', () => {
  it('is the prompt as its turn holds it, with no record of its own', () => {
    inspect(turn(), 'user:ajob_1');

    expect(screen.getByText('User · Run 7 · Step 1')).toBeInTheDocument();
    expect(fact('Event type')).toHaveTextContent('User input');
    expect(screen.queryByText('Attempt')).toBeNull();
    expect(screen.getByText('Fix').tagName).toBe('STRONG');

    fireEvent.click(screen.getByRole('tab', { name: 'Raw' }));
    expect(JSON.parse(box('User input').textContent!)).toEqual({
      job_id: 'ajob_1',
      task_prompt: '**Fix** the build',
    });
  });

  it('is a record of the attempt when it was sent into the running turn', () => {
    inspect(turn([ownerMessage('Also run the linter')]), '1:1');

    expect(screen.getByRole('heading', { name: 'Steer message' })).toBeInTheDocument();
    expect(screen.getByText('Also run the linter')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Raw' }));
    expect(screen.getByRole('button', { name: '#1 · message' })).toBeInTheDocument();
  });
});

describe('the Raw tab', () => {
  const ATTEMPT = turn([
    happened('init', { session_id: 'a' }),
    ...answer(2, [
      thinking('checking'),
      call('Bash', { command: 'ls' }, 'a.ts'),
      text('Done.', { facts: { output_truncated: true } }),
    ]),
  ]);
  const titles = () =>
    screen.getAllByRole('button', { name: /^#\d+ · / }).map((button) => button.textContent);

  it('lists what an answer is made of, folded, and asks the server for nothing', () => {
    inspect(ATTEMPT, '1:2', 'raw');

    expect(screen.getByText(/^3 stored records compose this step\./)).toBeInTheDocument();
    expect(screen.getByText('Truncated by the platform.')).toBeInTheDocument();
    expect(titles()).toEqual(['#2 · answer', '#3 · thinking', '#5 · text']);
    expect(boxes()).toEqual([]);

    const record = screen.getByRole('button', { name: '#3 · thinking' });
    expect(record).toHaveAttribute('aria-expanded', 'false');
    fireEvent.click(record);
    expect(record).toHaveAttribute('aria-expanded', 'true');
    expect(JSON.parse(box('#3 · thinking').textContent!)).toEqual(ATTEMPT.spans[2]);
    expect(request).not.toHaveBeenCalled();
  });

  it('copies them all as one JSON object per line', () => {
    inspect(ATTEMPT, '1:2', 'raw');
    fireEvent.click(screen.getByRole('button', { name: 'Copy all' }));

    const lines = writeText.mock.lastCall![0].split('\n');
    expect(lines.map((line) => JSON.parse(line))).toEqual(
      [2, 3, 5].map((no) => ATTEMPT.spans[no - 1]),
    );
  });

  it('counts a single record as one', () => {
    inspect(ATTEMPT, '1:1', 'raw');

    expect(screen.getByText(/^1 stored record composes this step\./)).toBeInTheDocument();
    expect(titles()).toEqual(['#1 · event · init']);
  });
});

describe('what a session said of its harness', () => {
  it('has tabs of its own', () => {
    inspectEvent('init', {
      model: 'glm-5.1',
      runtime_version: '2.1.220',
      harness: {
        tools: ['Bash', 'Read', 'mcp__relay__search'],
        mcp_servers: [{ name: 'relay', status: 'connected' }],
        permission_mode: 'bypassPermissions',
      },
    });

    expect(tabs()).toEqual(['System prompt', 'Tools']);
    expect(screen.getByRole('tab', { name: 'System prompt' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    expect(screen.getByText('The runtime does not report its system prompt.')).toBeInTheDocument();
    expect(fact('Runtime version')).toHaveTextContent('2.1.220');
    expect(fact('Model')).toHaveTextContent('glm-5.1');
    expect(screen.getByText('bypassPermissions')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: 'Tools' }));
    expect(screen.getByText('Bash')).toBeInTheDocument();
    expect(screen.getByText('mcp__relay__search')).toBeInTheDocument();
    expect(fact('relay')).toHaveTextContent('connected');
    const listed = 'About Names the CLI listed (3)';
    fireEvent.click(screen.getByRole('button', { name: listed }));
    expect(screen.getByRole('dialog', { name: listed })).toHaveTextContent(
      /does not report what each tool accepts/,
    );
  });

  it('says when the platform kept only part of the tool list', () => {
    const attempt = turn([
      happened('init', { harness: { tools: ['Bash'], tools_truncated: true } }),
    ]);
    inspect(attempt, '1:1', 'tools');
    expect(screen.getByText('Only the first 1 tool name was stored.')).toBeInTheDocument();
  });

  it('has no tabs of its own where the platform kept it as text', () => {
    inspectEvent('init', { harness: '{"tools": ["Bash"]}' });

    expect(tabs()).toEqual(['Summary', 'Raw']);
    expect(screen.queryByText(/reported no system prompt/)).not.toBeInTheDocument();
  });

  it('says so where a session start reported none', () => {
    inspectEvent('init', { session_id: 'pi-a' });

    expect(tabs()).toEqual(['Summary', 'Raw']);
    expect(screen.getByText(/reported no system prompt or tool list/)).toBeInTheDocument();
  });
});
