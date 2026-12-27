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
