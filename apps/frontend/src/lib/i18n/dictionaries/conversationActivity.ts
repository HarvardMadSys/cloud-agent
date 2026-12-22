// What a conversation shows about the work in its turns: the totals under the
// composer, one turn's measurements, the Tasks & subagents window, a subagent
// read as its own conversation, the recorded task and delegation cards, the
// live status line, and a question the agent asks while it runs.
//
// The numbers follow the rules their components state: a measure that was not
// taken is a dash, never a zero, and a timing derived from message arrival
// says so.

export const conversationActivityEn = {
  'threadStats.region': 'Task totals',
  // The whole task's time in the status line on top of the composer, before
  // its tool calls: "Elapsed 1m 0s · 4 tool calls".
  'threadStats.elapsed': 'Elapsed {duration}',
  'threadStats.title':
    'Every run of this task: time from each run’s start to its end, summed, and the tool calls the Trajectory lists. Context has the tokens, cache hits and where the time went.',

  'turnFooter.peakMemory': 'peak memory',
  'turnFooter.network': 'network',
  'turnFooter.notAvailable': 'Not available',
  'turnFooter.shared': 'Includes other calls running at the same time; an upper bound.',
  'turnFooter.accounted': 'Child processes only; peak memory is the largest single process.',
  'turnFooter.accountedPartial':
    'At least this much; some usage is missing. Child processes only; peak memory is the largest single process.',
  'turnFooter.timeSplit': 'Of {duration}: {tools} using tools, {rest} on other work.',
  'turnFooter.longestCall': 'Longest call: {tool} · {duration}',
  'turnFooter.measurements': 'Tool call measurements',
  'turnFooter.col.tool': 'Tool',
  'turnFooter.col.detail': 'Detail',
  'turnFooter.col.duration': 'Duration',
  'turnFooter.col.processes': 'Processes',
  'turnFooter.col.peakMemory': 'Peak memory',
  'turnFooter.col.program': 'Program',
  'turnFooter.col.started': 'Started',
  'turnFooter.col.lifetime': 'Lifetime',
  'turnFooter.col.exit': 'Exit',
  'turnFooter.col.toolCalls': 'Tool calls',
  'turnFooter.ioTitle':
    'Storage reads and writes, recorded when the process exits. Cached reads are excluded.',
  'turnFooter.toolCallsTitle': 'Related tool call numbers',
  'turnFooter.failed': 'failed',
  'turnFooter.approximate': 'Approximate duration',
  'turnFooter.unfinished': 'unfinished',
  'turnFooter.processesFloor': 'At least this many processes; some data is missing.',
  'turnFooter.truncated': 'This run made more calls than are listed here.',
  'turnFooter.stillRunning': 'still running',
  'turnFooter.processesIncomplete': 'Process data is incomplete.',
  'turnFooter.partial': 'Partial usage',
  'turnFooter.partialDetail':
    'Usage is available for {percent}% of this run. Actual usage may be higher.',
  'turnFooter.hide': 'Hide',
  // The task's tool calls on the composer's status line, after its time.
  'turnFooter.toolCalls.one': '{count} tool call',
  'turnFooter.toolCalls.other': '{count} tool calls',
  'turnFooter.processDetails': 'Process details',
  // While, and if, the shown run's process details fail to load; Retry follows.
  'turnFooter.loadingAttempt': 'Loading this run’s details…',
  'turnFooter.attemptUnavailable': 'Could not load this run’s details.',

  // The pane holds one list at a time, and its labels name it: `{name}` is
  // one of the two names below, and `{title}` the list's heading.
  'activityWindow.name.todos': 'to-dos',
  'activityWindow.name.subagents': 'subagents',
  'activityWindow.close': 'Close {name}',
  'activityWindow.region': '{title} pane',
  'activityWindow.details': '{title} details',
  'activityWindow.tasks': 'To-dos',
  'activityWindow.subagents': 'Subagents',
  'activityWindow.noTodos': 'The agent has not listed any to-dos in this run.',
  'activityWindow.current': 'Current',
  // Starts with `subagent.switch`, the words the transcript's switch shows.
  'activityWindow.switch': 'Switch to subagent: {title}',
  'activityWindow.switchTitle': 'Switch to this subagent',
  'activityWindow.stateNotRecorded': 'Agent state not recorded',
  'activityWindow.resize': 'Resize {name}',

  'liveStatus.region': 'Agent status',
  'liveStatus.elapsed': 'Elapsed activity time',
  // A CLI being started once its sandbox is ready, by the agent's name, then the
  // wait from its having the prompt to its first output.
  'liveStatus.starting': 'Starting {agent}…',
  'liveStatus.firstResponse': 'Waiting for the first response…',
  'liveStatus.runningTool': 'Running tool call',
  // Before the command or call that runs, such as "Running npm test".
  'liveStatus.running': 'Running',
  // The last lines a running command printed, under the status.
  'liveStatus.output': 'Latest output',
  'liveStatus.waiting': 'Thinking…',
  'liveStatus.receiving': 'Receiving LLM response',
  // The agent has ended its turn and the platform is saving the workspace and
  // ending the run. "Agent finished" waits for the run's end.
  'liveStatus.finishing': 'Finishing…',

  // The task header's status pill (`job-detail/RunStatusPill.tsx`), before the
  // run's time: one state for every place the page says it (`runState.ts`).
  'runState.region': 'Run status',
  'runState.queued': 'Queued',
  'runState.settingUp': 'Setting up',
  'runState.starting': 'Starting agent',
  'runState.awaitingFirst': 'Awaiting reply',
  'runState.thinking': 'Thinking',
  'runState.runningTool': 'Running tool',
  'runState.finishing': 'Finishing',
  'runState.stopping': 'Stopping',
  'runState.done': 'Done',
  'runState.stopped': 'Stopped',
  'runState.failed': 'Failed',

  // The run's own status rows in Chat, each one row that changes in place:
  // the sandbox getting ready, and a model provider's refusals being retried.
  'runStatus.settingUp': 'Setting up sandbox…',
  'runStatus.sandboxReady': 'Sandbox ready',
  'runStatus.providerBusy': 'The model provider is busy.',
  'runStatus.providerUnavailable': 'The model provider is temporarily unavailable.',
  'runStatus.providerWasBusy': 'The model provider was busy.',
  'runStatus.providerWasUnavailable': 'The model provider was temporarily unavailable.',
  'runStatus.retryNumber': '{attempt}',
  'runStatus.retryOf': '{attempt} of {limit}',
  'runStatus.retryingIn': 'Retrying ({progress}), next try in {seconds}s.',
  'runStatus.retryingInPlain': 'Retrying, next try in {seconds}s.',
  'runStatus.retryingNow': 'Retrying ({progress})…',
  'runStatus.retryingNowPlain': 'Retrying…',
  'runStatus.retried.one': 'Retried {count} time.',
  'runStatus.retried.other': 'Retried {count} times.',
  'runStatus.retryLine': '{reason} {outcome}',

  'subagent.region': 'Subagent: {title}',
  'subagent.back': '← Back to main agent',
  'subagent.badge': 'Subagent',
  'subagent.instructions': 'Instructions from the main agent',
  'subagent.fromMain': 'From the main agent',
  'subagent.activity': 'Subagent activity',
  'subagent.switch': 'Switch to subagent',
  'subagent.empty': 'No activity has been recorded for this subagent.',
  // How many calls a subagent made, beside the call that started it in Chat.
  'subagent.calls.one': '1 call',
  'subagent.calls.other': '{count} calls',

  // The pane beside Chat that holds the shown turn's subagents, one box each.
  'subagentPane.region': 'Subagents',
  'subagentPane.title': 'Subagents',
  'subagentPane.list': 'Subagents of this run',
  'subagentPane.show': 'Show subagents ({count})',
  'subagentPane.hide': 'Hide subagents ({count})',
  'subagentPane.close': 'Close subagents',
  'subagentPane.resize': 'Resize subagents',

  // A status a runtime recorded for a task or a delegated agent; one it does
  // not name here is shown as recorded.
  'toolActivity.status.pending': 'Pending',
  'toolActivity.status.inProgress': 'In progress',
  'toolActivity.status.completed': 'Completed',
  'toolActivity.status.blocked': 'Blocked',
  'toolActivity.status.failed': 'Failed',
  'toolActivity.status.cancelled': 'Cancelled',
  'toolActivity.status.deleted': 'Deleted',
  'toolActivity.status.running': 'Running',
  'toolActivity.status.starting': 'Starting',
  'toolActivity.status.errored': 'Errored',
  'toolActivity.status.closed': 'Closed',
  'toolActivity.status.notFound': 'Not found',
  // The names `toolActivity.ts` gives a recorded call.
  'toolActivity.title.plan': 'Plan',
  'toolActivity.title.tasks': 'To-dos',
  'toolActivity.title.createTask': 'Add to-do',
  'toolActivity.title.updateTask': 'Update to-do',
  'toolActivity.title.taskList': 'To-do list',
  'toolActivity.title.taskDetails': 'To-do details',
  'toolActivity.title.delegate': 'Delegate to a subagent',
  'toolActivity.title.start': 'Start subagent',
  'toolActivity.title.message': 'Message subagent',
  'toolActivity.title.wait': 'Wait for subagents',
  'toolActivity.title.close': 'Close subagent',
  'toolActivity.title.resume': 'Resume subagent',
  'toolActivity.title.followUp': 'Follow up with subagent',
  'toolActivity.title.interrupt': 'Interrupt subagent',
  'toolActivity.title.list': 'List subagents',
  'toolActivity.taskActivity': 'To-do activity',
  'toolActivity.prompt': 'Prompt',
  'toolActivity.message': 'Message',
  'toolActivity.tasksDone': '{completed} of {total} marked completed',
  'toolActivity.tasksProgress': '{completed} of {total}',
  'toolActivity.description': 'Description',
  'toolActivity.owner': 'Owner',
  'toolActivity.blockedBy': 'Blocked by',
  'toolActivity.blocks': 'Blocks',
  'toolActivity.noTasks': 'To-do details were not recorded in this call.',
  'toolActivity.background': 'Background requested',
  'toolActivity.foreground': 'Foreground requested',
  'toolActivity.target': 'Agent: {targets}',
  'toolActivity.targets': 'Agents: {targets}',
  'toolActivity.replyWaiting': "Waiting for the agent's reply…",
  'toolActivity.replyNotRecorded': "The agent's reply was not recorded.",
  'toolActivity.replyBackground':
    "Started in the background. This call returned only a launch notice, not the agent's reply.",
  'toolActivity.delegationFailed': 'The delegation call failed.',
  'toolActivity.delegationInterrupted': 'The delegation call was interrupted.',
  'toolActivity.reply': 'Subagent reply',
  'toolActivity.returned': 'Returned to the main agent',
  'toolActivity.noText': 'No text was returned.',
  'toolActivity.truncated': 'The stored reply was cut short; this is not the whole answer.',
  'toolActivity.showLess': 'Show less',
  'toolActivity.showFull': 'Show full reply',
  // A common call read from its arguments (`ToolCallReadingView.tsx`).
  'toolCall.command': 'Command',
  'toolCall.read': 'File read',
  'toolCall.change': 'File change',
  'toolCall.lines': 'lines {start}–{end}',
  'toolCall.fromLine': 'from line {start}',
  // An edit whose old and new text are the same.
  'toolCall.noChange': 'no change',
  'toolCall.addedLines': 'Lines added: {count}',
  'toolCall.changedLines': 'Lines added: {added}, removed: {removed}',
  'toolCall.diff': 'Change to {path}',
  'toolCall.noLines': 'No lines.',
  'toolCall.addedLine': 'Added:',
  'toolCall.removedLine': 'Removed:',
  'toolCall.moreLines': '… +{count} lines not shown',
  'toolCall.exitCode': 'Exit code {code}',
  'toolCall.stderrEnd': 'End of stderr',
  'toolCall.outputEnd': 'End of output',
  'toolCall.lastLines': 'last {shown} of {total} lines',

  'nativeQuestion.title': 'The agent has a question',
  'nativeQuestion.planApproval': 'Plan approval',
  'nativeQuestion.selectAll': 'Select all that apply.',
  'nativeQuestion.requestChanges': 'Request changes',
  'nativeQuestion.other': 'Other',
  'nativeQuestion.feedback': 'Your feedback',
  'nativeQuestion.answer': 'Your answer',
  'nativeQuestion.refresh': 'Refresh',
  'nativeQuestion.skip': 'Skip question',
  'nativeQuestion.later': 'Answer later',
  'nativeQuestion.send': 'Send answer',
  'nativeQuestion.sending': 'Sending…',
  'nativeQuestion.checkFailed': 'Could not check for questions.',
  'nativeQuestion.waiting': 'The agent is waiting for your answer.',
  'nativeQuestion.review': 'Review question',
  'nativeQuestion.gone':
    'This question is no longer available. Refresh to check for a new question.',
};
