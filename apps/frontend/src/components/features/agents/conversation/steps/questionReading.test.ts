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
          { label: 'Write it only', description: 'Uncompiled.' },
          { label: 'Retry', description: undefined },
        ],
        answer: undefined,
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
