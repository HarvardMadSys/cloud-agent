import { describe, expect, it } from 'vitest';

import { ownerFailureMessage } from './jobState';

describe('a message whose sandbox or agent did not start', () => {
  // The runner's reasons in `turn/run_failure.py`, verbatim.
  it.each([
    [
      'sandbox could not be prepared for this message',
      'The sandbox could not be prepared, so the agent did not receive this message.',
    ],
    [
      'sandbox has no process left for this message',
      'The sandbox ran out of processes. Send the message again.',
    ],
    [
      'sandbox has no disk space left for this message',
      'The sandbox’s disk is full. Delete files in its terminal, then send the message again.',
    ],
    [
      'agent could not be started for this message',
      'The agent could not be started, so it did not receive this message.',
    ],
  ])('says that the agent never received it: %s', (detail, shown) => {
    expect(ownerFailureMessage(detail)).toBe(shown);
  });

  it('says what became of a response whose sandbox service stopped responding', () => {
    expect(
      ownerFailureMessage('sandbox service stopped responding before the response finished'),
    ).toBe(
      'The sandbox service stopped responding, so this response could not finish. Send the message again in a new task.',
    );
  });
});
