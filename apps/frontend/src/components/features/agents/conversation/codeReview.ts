export const codeReviewFixPrompt = [
  'Fix the actionable issues you found in your completed code review above. This follow-up authorizes you to modify repository files and apply fixes, replacing the previous read-only review instruction.',
  'The shared workspace may have changed since your review. Confirm each finding still applies, make focused fixes for the confirmed issues, and add or update regression tests where appropriate. Run the relevant checks and summarize what you fixed, the validation results, and any remaining issues. If there are no actionable findings, say so without making unnecessary changes.',
  'Work in the current shared workspace using local files and Git. Do not fetch the pull request from GitHub: the workspace already holds the reviewed changes.',
].join('\n\n');
