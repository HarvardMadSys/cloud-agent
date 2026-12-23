import { describe, expect, it } from 'vitest';

import { withoutGoalReport } from './goalReport';

const REPORT =
  '```cloud-agent-goal-report\n{"version":1,"outcome":"complete","reason":"hello.txt exists"}\n```';

describe('withoutGoalReport', () => {
  it('drops the report a reply ends with', () => {
    expect(withoutGoalReport(`Created hello.txt and checked it.\n\n${REPORT}\n`)).toBe(
      'Created hello.txt and checked it.',
    );
  });

  it('drops a report still being written', () => {
    expect(withoutGoalReport('Done.\n```cloud-agent-goal-report\n{"version":1,"outc')).toBe(
      'Done.',
    );
  });

  it('keeps three backticks inside the report from ending it', () => {
    const report =
      '```cloud-agent-goal-report\n{"version":1,"outcome":"complete","reason":"ran ```ls```"}\n```';
    expect(withoutGoalReport(`Done.\n${report}`)).toBe('Done.');
  });

  it('keeps a block with text after it, which is not a report', () => {
    const text = `Done.\n${REPORT}\nOne more thing.`;
    expect(withoutGoalReport(text)).toBe(text);
  });

  it('keeps a reply that only names the protocol, or uses another fence', () => {
    const prose = 'I will end with a cloud-agent-goal-report block once done.';
    const other = 'Done.\n```json\n{"version":1}\n```';
    expect(withoutGoalReport(prose)).toBe(prose);
    expect(withoutGoalReport(other)).toBe(other);
  });
});
