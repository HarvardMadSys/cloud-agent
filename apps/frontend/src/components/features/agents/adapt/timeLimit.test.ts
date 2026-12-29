import { describe, expect, it } from 'vitest';
import { ownerFailureMessage } from './jobState';

const settled = (seconds: number) =>
  `shared Agent CLI turn exceeded its execution timeout of ${seconds} seconds; send a message to continue`;

describe('a turn that reached its time limit', () => {
  it('names the limit and says how to go on when the chat was kept', () => {
    expect(ownerFailureMessage(settled(7200))).toBe(
      'This response reached the time limit of 2 hours and was stopped. Send a message to continue.',
    );
  });

  it.each([
    [3600, '1 hour'],
    [60, '1 minute'],
    [5400, '90 minutes'],
    [90, '90 seconds'],
  ])('writes %i seconds as %s', (seconds, limit) => {
    expect(ownerFailureMessage(settled(seconds))).toContain(`the time limit of ${limit} and`);
  });

  it('does not offer to continue a chat that was given up', () => {
    expect(ownerFailureMessage('shared Agent CLI turn exceeded its execution timeout')).toBe(
      'This response took too long and was stopped.',
    );
  });
});

describe('a run that was cut short in a chat that goes on', () => {
  const told =
    "This run was interrupted. The agent may have worked on for a while, and commands it started may go on until your next message. Your message or the run's last steps may be missing from its memory. Check the files, then send a message to go on.";
  const shown =
    'This run was interrupted. The agent may have worked on for a while, and commands it started may go on until your next message. It may not remember your message or its last steps. Check the files, then send a message to go on.';

  const notSent =
    'This run was interrupted. Your message did not reach the agent. Send it again to go on.';

  it.each([
    [told, shown],
    [notSent, notSent],
    [`${notSent} (no answer)`, `${notSent} Reason: no answer`],
    [`Your model was removed. ${told}`, `Your model was removed. ${shown}`],
    [`${told} (agent reported an error: overloaded (529))`, `${shown} Reason: overloaded (529)`],
  ])('says what may be missing and how to go on: %s', (detail, expected) => {
    expect(ownerFailureMessage(detail)).toBe(expected);
  });
});
