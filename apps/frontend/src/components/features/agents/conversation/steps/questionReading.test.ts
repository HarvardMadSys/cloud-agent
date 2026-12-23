import { describe, expect, it } from 'vitest';

import type { ToolUseEvent } from '../../types';
import { askedQuestions } from './questionReading';

const LEAN = 'Lean 4 cannot be downloaded. How should I go on?';
const TESTS = 'Which "suites" should run?';

function asked(change: Partial<ToolUseEvent> = {}, questions: unknown = [{ question: LEAN }]) {
  return askedQuestions({
    kind: 'tool_use',
    tool: 'AskUserQuestion',
    detail: '',
    input: { questions },
    resultState: 'received',
    ...change,
  });
}
const answers = (change: Partial<ToolUseEvent>, questions?: unknown) =>
  asked(change, questions)?.map(({ answer }) => answer);

describe('a question to the owner', () => {
  it('is read with its options', () => {
    const options = [
      { label: 'Write it only', description: 'Uncompiled.' },
      { label: 'Retry' },
      {},
    ];
    expect(asked({}, [{ question: LEAN, header: 'Lean', options }])).toEqual([
      {
        question: LEAN,
        options: [
          { label: 'Write it only', description: 'Uncompiled.', chosen: false },
          { label: 'Retry', description: undefined, chosen: false },
        ],
        answer: undefined,
        written: false,
      },
    ]);
  });

  it('takes its answer from the recorded answers, or else from the sentence', () => {
    const structuredOutput = { answers: { [LEAN]: 'Retry' } };
    expect(answers({ structuredOutput })).toEqual(['Retry']);

    const two = [{ question: LEAN }, { question: TESTS }];
    const said = `User has answered your questions: "${LEAN}"="Write it only, for now", "${TESTS}"="Unit". You can now continue with the user's answers in mind.`;
    expect(answers({ output: [said] }, two)).toEqual(['Write it only, for now', 'Unit']);
    expect(answers({ output: [`"${LEAN}"="Retry"`] }, two)).toEqual(['Retry', undefined]);
  });

  it('takes an answer whole, whatever its punctuation', () => {
    const two = [{ question: LEAN }, { question: TESTS }];
    const wrote = 'Use "main". Not dev", "or so';
    const said = `User has answered your questions: "${LEAN}"="${wrote}", "${TESTS}"="All. "Slow" ones too.". You can now continue with the user's answers in mind.`;
    expect(answers({ output: [said] }, two)).toEqual([wrote, 'All. "Slow" ones too.']);
    expect(answers({ output: [`"${LEAN}"="${wrote}".`] })).toEqual([wrote]);
  });

  describe('names the options chosen', () => {
    const choose = (answer: string, labels: string[], change: object = {}) => {
      const options = labels.map((label) => ({ label }));
      const structuredOutput = { answers: { [LEAN]: answer } };
      const [read] = asked({ structuredOutput }, [{ question: LEAN, options, ...change }])!;
      const chosen = read.options.filter((option) => option.chosen).map(({ label }) => label);
      return { chosen, written: read.written };
    };

    it('by their whole label', () => {
      const labels = ['Yes', 'Yes, delete it'];
      expect(choose('Yes, delete it', labels)).toEqual({
        chosen: ['Yes, delete it'],
        written: false,
      });
      expect(choose('Neither, Yes', labels)).toEqual({ chosen: [], written: true });
    });

    it.each(['multiSelect', 'multiple'])('and several where that was allowed (%s)', (field) => {
      const several = (answer: string) =>
        choose(answer, ['Unit', 'Browser', 'Unit, slow'], { [field]: true });
      expect(several('Unit, Browser')).toEqual({ chosen: ['Unit', 'Browser'], written: false });
      expect(several('Unit, slow, Browser')).toEqual({
        chosen: ['Browser', 'Unit, slow'],
        written: false,
      });
      // The owner's own words among them: shown as they were given.
      expect(several('Unit, and lint')).toEqual({ chosen: [], written: true });
      expect(several('Unit')).toEqual({ chosen: ['Unit'], written: false });
    });
  });

  it('has no answer where none is recorded, or the call did not go through', () => {
    expect(answers({ output: ['The user is away.'] })).toEqual([undefined]);
    const output = [`"${LEAN}"="Retry"`];
    expect(answers({ output, resultState: 'failed' })).toEqual([undefined]);
    expect(answers({ output: [`"${LEAN}"="Ret`] })).toEqual([undefined]);
  });

  it('is no other tool’s, nor one without questions to read', () => {
    expect(asked({ tool: 'question' })).not.toBeNull();
    expect(asked({ tool: 'Bash' })).toBeNull();
    expect(asked({ mcpServer: 'forms', tool: 'question' })).toBeNull();
    expect(asked({}, [])).toBeNull();
    expect(asked({}, 'What now?')).toBeNull();
    expect(asked({}, [{ question: LEAN }, { header: 'No words' }])).toBeNull();
  });
});
