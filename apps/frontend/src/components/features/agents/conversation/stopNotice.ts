// Claude Code answers a stopped call with an error result whose text is written for the model,
// recorded as cancelled (`native_tool_status: cancelled`), so Chat leaves it to the Trajectory.
// Codex records an interrupted call's own output, which is not an error.

export function isStopNotice(
  resultState: string | undefined,
  isError: boolean | undefined,
): boolean {
  return resultState === 'cancelled' && isError === true;
}
