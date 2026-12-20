// A call stopped before it ended, such as by the owner's Stop. Claude Code
// answers such a call with an error result whose text tells the model it was
// stopped, and the host records that result as cancelled
// (`native_tool_status: cancelled`). The text is written for the model, so
// Chat shows it only in the Detailed view, as the message sent to the agent.
// Codex records an interrupted call's own result, which is not an error: that
// is the call's output, and it shows as output.

/** Whether a call's recorded result is the runtime's message to the agent about the stop. */
export function isStopNotice(
  resultState: string | undefined,
  isError: boolean | undefined,
): boolean {
  return resultState === 'cancelled' && isError === true;
}
