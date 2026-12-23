import { describe, expect, it } from 'vitest';

import { ownerFailureMessage } from './jobState';

describe('a message whose sandbox or agent did not start', () => {
  // The runner's SANDBOX_NOT_PREPARED and AGENT_NOT_STARTED, verbatim.
  it.each([
    [
      'sandbox could not be prepared for this message',
      'The sandbox could not be prepared, so the agent did not receive this message.',
    ],
    [
      'agent could not be started for this message',
      'The agent could not be started, so it did not receive this message.',
    ],
  ])('says that the agent never received it: %s', (detail, shown) => {
    expect(ownerFailureMessage(detail)).toBe(shown);
  });
});
