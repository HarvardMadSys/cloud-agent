// @vitest-environment jsdom
import '@testing-library/jest-dom/vitest';

import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import type { AgentJobApi } from '@/lib/api/agents';
import type { AttemptLog, ToldSpan } from '@/lib/trajectory/spans';
import { jobRow } from '@/test/agentJobs';
import { attemptLog, happened, text } from '@/test/trajectories';
import { Harness, InspectorHarness } from '@/test/trajectoryHarness';

afterEach(cleanup);

const at = (second: number) => new Date(Date.UTC(2026, 7, 19, 10, 0, second)).toISOString();

const stage = (name: string, second: number, fields: Partial<ToldSpan> = {}) =>
  happened(name, fields.data, { started_at: at(second), ...fields });

/** The workspace is prepared from the fourth second to the ninth. */
const STAGES = [
  stage('started', 3),
  stage('workspace_preparing', 4, { duration_ms: 5000 }),
  stage('checked_out', 5),
];
/** The same, cut off before the workspace was ready. */
const CUT_OFF = [STAGES[0], stage('workspace_preparing', 4, { state: 'open' }), STAGES[2]];
const ANSWER = text('Done.', { started_at: at(12) });

const row = (fields: Partial<AgentJobApi> = {}): AgentJobApi =>
  jobRow({
    id: 'ajob_1',
    repo: 'acme/widgets',
    turn_no: 1,
    state: 'succeeded',
    current_attempt_id: 1,
    task_prompt: 'Fix it',
    created_at: at(0),
    ...fields,
  });

/** An attempt at the turn that a host claimed at the first second. */
const attempt = (spans: Parameters<typeof attemptLog>[0], fields: Partial<AttemptLog> = {}) =>
  attemptLog(spans, { started_at: at(1), ...fields });

function open(log: AttemptLog, job = row(), tab: 'summary' | 'raw' = 'summary') {
  const selection = { kind: 'step', stepKey: 'setup:1', tab } as const;
  render(<InspectorHarness attempts={[log]} jobs={[job]} selection={selection} />);
}

const cells = () =>
  within(screen.getByRole('table', { name: 'Setup stages' }))
    .getAllByRole('row')
    .slice(1)
    .map((line) =>
      within(line)
        .getAllByRole('cell')
        .map((cell) => cell.textContent),
    );

const fact = (name: string) => screen.getByText(name, { selector: 'dt' }).nextElementSibling;

function expectAbout(words: string) {
  fireEvent.click(screen.getByRole('button', { name: 'About Setup stages' }));
  expect(screen.getByRole('dialog', { name: 'About Setup stages' })).toHaveTextContent(words);
}

it('lists each stage in the order it came, with its offset from the claim and its duration', () => {
  open(attempt([...STAGES, ANSWER]));

  expect(cells()).toEqual([
    ['Container started', '+2s', '2s'],
    ['Preparing workspace', '+3s', '1s'],
    ['Repository ready', '+4s', '1s'],
    ['Workspace ready', '+8s', '4s'],
  ]);
});

it('says how long the setup took, and which attempt it was of', () => {
  open(attempt([...STAGES, ANSWER], { attempt_no: 2 }));

  expectAbout('Times count from the host taking the run.');
  expect(fact('Container')).toHaveTextContent(/^2s$/);
  expect(fact('Workspace')).toHaveTextContent(/^6s$/);
  expect(fact('Attempt')).toHaveTextContent(/^2$/);
  expect(screen.getByRole('heading', { name: 'Sandbox setup' })).toBeInTheDocument();
  // It has no step number to say.
  expect(screen.getByText('Event · Run 1')).toBeInTheDocument();
});

it('counts from the first stage when the claim is not recorded', () => {
  open(attempt([...STAGES, ANSWER], { started_at: null }));

  expect(cells()[0]).toEqual(['Container started', '+0ms', '—']);
  expectAbout('Times count from the first recorded stage.');
});

it('shows the result, the time and the words of each script', () => {
  const prepared = stage('environment_prepared', 7, {
    data: {
      steps: [
        { phase: 'setup', state: 'succeeded', duration_seconds: 1.5, detail: 'npm ci' },
        { phase: 'start', state: 'skipped', ran: false, duration_seconds: 0 },
      ],
    },
  });
  open(attempt([STAGES[0], prepared, ANSWER]));

  expect(cells().slice(1)).toEqual([
    ['Environment scripts', '+6s', '4s'],
    ['Setup scriptCompletednpm ci', '1.5s'],
    ['Start scriptSkipped', '—'],
  ]);
  expectAbout('A script that ran in an earlier run keeps its result and time from then.');
});

/** The recorded reason of a failure that is not a script's own. */
const FAILURE = 'sandbox could not be prepared for this message';
const failed = (output: string) => happened('error', {}, { output, state: 'failed' });

it('says after which stage the setup failed, and the reason the attempt recorded', () => {
  open(attempt([...CUT_OFF, failed(FAILURE)]), row({ state: 'failed' }));

  expect(cells().at(-1)).toEqual([
    `The attempt failed after this stage, before the sandbox was ready.${FAILURE}`,
  ]);
});

it('names the script that failed, with the end of its output', () => {
  const said = 'Environment setup failed (3): npm ci\nnpm ERR! 401';
  const shown = 'The environment’s setup script failed with exit code 3.\nnpm ci\nnpm ERR! 401';
  open(attempt([...CUT_OFF, failed(said)]), row({ state: 'failed', detail: said }));

  expect(cells().at(-1)).toEqual([
    `The attempt failed after this stage, before the sandbox was ready.${shown}`,
  ]);
});

it('gives the run’s own reason when the attempt recorded none', () => {
  open(attempt(CUT_OFF), row({ state: 'failed', detail: 'The disk is full.' }));

  expect(cells().at(-1)).toEqual([
    'The attempt failed after this stage, before the sandbox was ready.The disk is full.',
  ]);
});

it('says plainly that an attempt did not finish', () => {
  const superseded = happened('attempt_superseded', { reason: 'lease_expired' });
  const log = attempt([...CUT_OFF, superseded], { status: 'superseded' });
  open(log, row({ state: 'running', current_attempt_id: 2 }));

  expect(screen.getByText('Did not finish')).toBeInTheDocument();
  expect(cells().at(-1)).toEqual([
    'The attempt did not finish. No later stage was recorded.The platform ended it because its host stopped renewing the lease.',
  ]);
});

it('keeps every stored record in Raw', () => {
  open(attempt([...STAGES, ANSWER]), row(), 'raw');

  expect(screen.getByText(/^3 stored records compose this step\./)).toBeInTheDocument();
  expect(
    screen.getAllByRole('button', { name: /^#\d · event · / }).map((button) => button.textContent),
  ).toEqual([
    '#1 · event · started',
    '#2 · event · workspace_preparing',
    '#3 · event · checked_out',
  ]);
});

it('is a row of the list that no count of steps includes', () => {
  const onSelectStep = vi.fn();
  const log = attempt([...STAGES, ANSWER]);
  render(<Harness attempts={[log]} rows={[row()]} onSelectStep={onSelectStep} />);

  const setup = screen.getByRole('button', { name: /Sandbox setup/ });
  expect(setup).toHaveTextContent('4 stages');
  // The figure of Chat's own setup row.
  expect(setup.querySelector('[data-step-duration]')).toHaveTextContent('8s');
  expect(screen.getByText('2 steps')).toBeInTheDocument();
  fireEvent.click(setup);
  expect(onSelectStep).toHaveBeenCalledWith('setup:1');
});
