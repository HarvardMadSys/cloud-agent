import { describe, expect, it } from 'vitest';
import {
  AGENT_IDS,
  EXAMPLES,
  MEMORY_RULE,
  RULE_COMMAND,
  STAGES,
  changedFiles,
  frameAfter,
  initialFrame,
  isLive,
  stageBeats,
  stageDuration,
  visibleTerminal,
  type DemoFrame,
} from './demoScript';

/** Every frame stage 0 of the example at `index` passes through, in order. */
function askingFrames(index: number): DemoFrame[] {
  const frames: DemoFrame[] = [];
  let frame = frameAfter(EXAMPLES[index], -1, 'kilo');
  for (const beat of stageBeats(EXAMPLES[index], 0)) {
    frame = { ...frame, ...beat.patch };
    frames.push(frame);
  }
  return frames;
}

describe('the home page demo script', () => {
  it.each(EXAMPLES.map((example) => [example.title, example] as const))(
    '%s plays from a new conversation on the agent last used through every step to a pull request shown only after it is asked for',
    (_, example) => {
      const start = frameAfter(example, -1, 'kilo');
      expect(start).toEqual(initialFrame('kilo'));
      expect(start.sent).toBe(false);
      expect(start.row).toBe('hidden');

      const asked = frameAfter(example, 0, 'kilo');
      expect(asked.agent).toBe(example.agent);
      expect(asked.highlight).toBe(example.agent);
      expect(asked.picker).toBe(false);
      expect(asked.typed).toBe(example.prompt);
      expect(asked.sent).toBe(false);

      const worked = frameAfter(example, 1, 'kilo');
      expect(worked).toMatchObject({
        sent: true,
        typed: '',
        worked: 'done',
        stepsStarted: example.steps.length,
        stepsDone: example.steps.length,
        row: 'hidden',
      });
      expect(isLive(worked)).toBe(false);
      expect(visibleTerminal(example, worked)).toEqual(
        example.steps.flatMap((step) => step.terminal ?? []),
      );

      let frame = worked;
      for (const beat of stageBeats(example, 2)) {
        frame = { ...frame, ...beat.patch };
        if (frame.checksPassed) expect(frame.row).toBe('opened');
      }
      expect(frame).toMatchObject({ pane: 'changes', answer: true, row: 'opened' });
      expect(frame.checksPassed).toBe(true);
    },
  );

  it('prints a step’s command when it starts and its result when it ends', () => {
    const example = EXAMPLES[0];
    const failing = example.steps.findIndex((step) => step.result === '1 failed');
    const started = { ...initialFrame('claude'), stepsStarted: failing + 1, stepsDone: failing };
    expect(visibleTerminal(example, started).map((line) => line.text)).toEqual([
      '$ npm test -- csv',
    ]);
    const done = { ...started, stepsDone: failing + 1 };
    expect(visibleTerminal(example, done).map((line) => line.tone)).toEqual([
      'command',
      'bad',
      'dim',
    ]);
  });

  it('has the agent at work from the send to its last call, and again on the pull request', () => {
    const example = EXAMPLES[0];
    expect(isLive(frameAfter(example, 0, 'kilo'))).toBe(false);
    let frame = frameAfter(example, 0, 'kilo');
    const working: boolean[] = [];
    for (const stage of [1, 2] as const) {
      for (const beat of stageBeats(example, stage)) {
        frame = { ...frame, ...beat.patch };
        working.push(isLive(frame));
      }
    }
    // One run of beats for the task, and one for the pull request.
    const turns = working.filter((live, index) => live && !working[index - 1]);
    expect(turns).toHaveLength(2);
    expect(working[0]).toBe(true);
    expect(working.at(-1)).toBe(false);
  });

  it('counts the changed files as the edits finish, up to those of the pull request', () => {
    for (const example of EXAMPLES) {
      const counts = example.steps.map((_, index) =>
        changedFiles(example, { ...initialFrame('claude'), stepsDone: index + 1 }),
      );
      expect(changedFiles(example, initialFrame('claude'))).toBe(0);
      expect(counts).toEqual([...counts].sort((a, b) => a - b));
      expect(counts.at(-1)).toBe(example.pr.files);
    }
  });

  it('gives each stage a positive duration that is the sum of its beats', () => {
    for (const example of EXAMPLES) {
      for (const stage of STAGES) {
        const beats = stageBeats(example, stage);
        expect(beats.every((beat) => beat.wait > 0)).toBe(true);
        expect(stageDuration(example, stage)).toBe(
          beats.reduce((total, beat) => total + beat.wait, 0),
        );
      }
    }
  });

  it('shows auto-memory first, then agentability, one feature per example', () => {
    expect(EXAMPLES.map((example) => example.id)).toEqual(['memory', 'agentability']);
    expect(EXAMPLES.find((example) => example.followsSuggestion)?.id).toBe('agentability');
    expect(EXAMPLES.filter((example) => example.draft).map((example) => example.id)).toEqual([
      'agentability',
    ]);
  });

  it('types a prompt with no draft in full, then sends it', () => {
    EXAMPLES.forEach((example, index) => {
      if (example.draft) return;
      const frames = askingFrames(index);
      for (const frame of frames.slice(0, -1)) {
        expect(example.prompt.startsWith(frame.typed)).toBe(true);
        expect(frame.sendPressed).toBe(false);
      }
      expect(frames.at(-1)).toMatchObject({ typed: example.prompt, sendPressed: true });
      expect(frames.every((frame) => frame.rewrite === 'idle')).toBe(true);
    });
  });

  it('rewrites a draft into the prompt before anything is sent', () => {
    const index = EXAMPLES.findIndex((example) => example.draft);
    const { draft, prompt } = EXAMPLES[index];
    expect(draft && draft.length).toBeLessThan(prompt.length / 2);
    expect(draft).not.toMatch(/success|test/i);
    expect(prompt).toMatch(/^Success criteria: tests /m);
    const frames = askingFrames(index);
    const rewritten = frames.findIndex((frame) => frame.rewrite === 'done');
    for (const frame of frames.slice(0, rewritten)) {
      expect(draft?.startsWith(frame.typed)).toBe(true);
      expect(frame.sendPressed).toBe(false);
    }
    expect(frames.map((frame) => frame.rewrite)).toEqual(
      expect.arrayContaining(['pressed', 'busy', 'done']),
    );
    expect(frames[rewritten]).toMatchObject({ typed: prompt, suggestion: true });
    expect(frames.at(-1)).toMatchObject({ typed: prompt, rewrite: 'done', sendPressed: true });
    expect(frameAfter(EXAMPLES[index], 1, 'kilo').rewrite).toBe('idle');
  });

  it('saves a rule as a memory first, which every later example follows', () => {
    const [first, ...later] = EXAMPLES;
    expect(first.prompt).toContain(RULE_COMMAND);
    expect(first.steps[0]).toMatchObject({ kind: 'tool', path: 'memory_save', note: MEMORY_RULE });
    expect(MEMORY_RULE).toContain(RULE_COMMAND);
    for (const example of [first, ...later]) {
      expect(example.steps.at(-1)).toMatchObject({ kind: 'run', path: RULE_COMMAND });
      expect(example.steps.at(-1)?.result).toMatch(/passed$/);
      expect(example.steps.at(-1)?.failed).toBeUndefined();
    }
    // A later draft or prompt never repeats the rule: the memory carries it.
    for (const example of later) {
      expect(example.prompt).not.toContain(RULE_COMMAND);
      expect(example.draft ?? '').not.toContain(RULE_COMMAND);
    }
  });

  it('lights the suggestion only while the example that follows it is asked', () => {
    EXAMPLES.forEach((example, index) => {
      const frames = askingFrames(index);
      const lit = frames.some((frame) => frame.suggestion);
      expect(lit).toBe(example.followsSuggestion === true);
      expect(frameAfter(example, 1, 'kilo').suggestion).toBe(false);
    });
    expect(EXAMPLES.filter((example) => example.followsSuggestion)).toHaveLength(1);
  });

  it('plays each example on a different agent the app runs', () => {
    const agents = EXAMPLES.map((example) => example.agent);
    expect(new Set(agents).size).toBe(agents.length);
    for (const agent of agents) expect(AGENT_IDS).toContain(agent);
  });
});
