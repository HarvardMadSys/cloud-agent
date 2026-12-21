// A conversation's goal (`goal/GoalBar.tsx`). The `/goal` command's entry in
// the command menu is in `./composerCommands.ts`.

export const goalEn = {
  // Everything here is the compact band above the message box and the `/goal`
  // command below it. There is no dialog, so there is no dialog copy.
  'goal.region': 'Current goal',
  'goal.options': 'Goal options',
  'goal.needsInput': 'Needs your input',
  'goal.objective': 'Objective',
  'goal.objectiveTooLong': 'An objective can be at most {max} characters.',
  // Rounds are a count, and a total only when the owner stated one themselves.
  // "1/10" for a goal nobody bounded reported a limit that did not exist.
  'goal.roundsRun': '{used} rounds run',
  'goal.roundsBounded': 'Rounds: {used} of at most {max}',
  'goal.active': 'In progress',
  'goal.activeWaiting': 'Waiting for next round',
  'goal.activeRepairing': 'Updating report',
  'goal.paused': 'Paused',
  'goal.pausedFork': 'Forked task — the goal will not continue on its own',
  'goal.pausedRunning': 'The round already running will finish; use Stop to end it now.',
  'goal.pauseHint': 'Stops the goal after the round in flight; use Stop to interrupt it now.',
  'goal.complete': 'Complete',
  'goal.completeReported': 'Reported complete by the agent.',
  'goal.pause': 'Pause',
  'goal.resume': 'Resume',
  'goal.edit': 'Edit goal',
  'goal.clear': 'Clear goal',
  'goal.actionFailed': 'Could not update the goal',
  'goal.commandFailed': 'Could not set the goal',
  // What each control does, said for a pointer rather than for a screen
  // reader: the name is the verb, the tooltip is the consequence.
  'goal.resumeHint': 'Continue the goal and queue its next round',
  'goal.editHint': 'Change the objective; the round in flight is left alone',
  'goal.clearHint': 'Remove the goal and stop future rounds; the task and its history stay',
  'goal.clearConfirm': 'Clear this goal? Future rounds stop; the task and its history stay.',
  // The one bound that exists is one the owner wrote, and nothing in the
  // product edits it. So Resume is what lifts it, and the band says so.
  'goal.limitResumeLifts':
    'Resuming continues without the {max}-round limit you set for this goal.',
  'goal.limitResumeLiftsHint': 'Resume without the round limit you set',
  // Editing happens on the band, so these are the buttons beside the words
  // rather than the footer of a dialog.
  'goal.editSave': 'Save',
  'goal.editSaving': 'Saving…',
  'goal.editCancel': 'Cancel',
  // `/goal` with nothing after it is not an objective. The composer asks for
  // the rest of the sentence instead of creating an empty goal or sending the
  // token to the model as prose.
  'goal.needsObjective': 'Add what “done” means — e.g. /goal make the unit tests pass',
  // Why a goal stopped, one phrase per reason the platform records.
  'goal.pauseUser': 'you paused it',
  'goal.pauseFork': 'this task was forked',
  'goal.pauseNeedsInput': 'the agent needs input from you',
  'goal.pauseRoundLimit': 'all rounds used',
  'goal.pauseExecutionFailed': 'a round failed',
  'goal.pauseCancelled': 'a round was cancelled',
  'goal.pauseReportInvalid': 'the completion report could not be read',
  'goal.pauseReportUnavailable': "the agent's final message could not be read",
  'goal.pauseRuntimeUnsupported': 'this task’s agent cannot report goal progress',
  'goal.pauseContextLost': 'the sandbox context was lost',
  'goal.pauseAccessDenied': 'the repository is no longer accessible',
  'goal.pauseQuotaUnavailable': 'the inference quota is unavailable',
  'goal.pauseSchedulingFailed': 'the next round could not be scheduled',
  'goal.pauseArchived': 'the task was archived',
  'goal.pauseUnknown': 'it stopped',
  // A goal round is the platform's own turn, not something the user typed.
  'goal.turnWork': 'Round {round} · automatic',
  'goal.turnRepair': 'Repair round',
  'goal.reportComplete': 'complete',
  'goal.reportNeedsInput': 'needs input',
  'goal.reportUnreadable': 'the report could not be read',
};
