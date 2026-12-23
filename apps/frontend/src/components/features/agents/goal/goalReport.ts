/** The fence a goal's report comes in, as `cloud_agent/goals/report.py` reads it. */
const REPORT_OPENING = /(^|\n)```cloud-agent-goal-report[^\S\n]*(?:\n|$)/;
const BLANK_TO_LINE_END = /[^\S\n]*(?:\n|$)/y;

/**
 * A reply without the goal report it ends with. The report is addressed to the platform, which
 * shows what it said on the round's own row; a block with text after it is not a report, and stays.
 * A block not yet closed is a report still being written.
 */
export function withoutGoalReport(text: string): string {
  const opening = REPORT_OPENING.exec(text);
  if (!opening) return text;
  const close = closingFence(text, opening.index + opening[0].length);
  if (close !== -1 && text.slice(close + 3).trim()) return text;
  return text.slice(0, opening.index).trimEnd();
}

/** Where the block's closing fence starts, or `-1`: three backticks with only blanks after them. */
function closingFence(text: string, from: number): number {
  let index = text.indexOf('```', from);
  while (index !== -1 && !blankToLineEnd(text, index + 3)) {
    index = text.indexOf('```', index + 3);
  }
  return index;
}

function blankToLineEnd(text: string, at: number): boolean {
  BLANK_TO_LINE_END.lastIndex = at;
  return BLANK_TO_LINE_END.test(text);
}
