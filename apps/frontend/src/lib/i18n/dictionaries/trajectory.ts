// A conversation's Trajectory view and the inspector beside it: the execution
// overview and its time breakdown, the step list, one step's details, and one
// turn's run details.
//
// A value that was not recorded says so rather than being guessed, and a
// timing read from message arrival is marked as approximate.

export const trajectoryEn = {
  'trajectory.region': 'Trajectory',
  'trajectory.noEvents':
    'This task stored no events. A task that ran before event capture, or one whose first run never started, has nothing to show here.',
  'trajectory.overview': 'Execution overview',
  'trajectory.overviewOpen': 'Show the whole overview',
  'trajectory.overviewFold': 'Fold the overview to one line',
  'trajectory.steps.one': '{count} step',
  'trajectory.steps.other': '{count} steps',
  'trajectory.mode': 'Overview projection',
  'trajectory.byOrder': 'Steps',
  'trajectory.byOrderTitle': 'Project the steps by the order they happened in',
  'trajectory.byTime': 'Time',
  'trajectory.byTimeTitle': 'Project the steps by the time the platform recorded',
  'trajectory.noTiming': 'This run recorded no timing to project',
  'trajectory.compressGaps': 'Compress gaps',
  'trajectory.compressGapsTitle':
    'Leave out idle time longer than a second. A break marks each place time was left out.',
  'trajectory.gapRemoved': '{duration} of idle time left out here',
  'trajectory.track': 'Execution overview; scroll to zoom, drag to select',
  'trajectory.span': '{label} ({kind}, step {step})',
  'trajectory.spanTitle': '{label} ({kind})',
  'trajectory.spanPartial': 'Its start or its end is not recorded.',
  // What kind of step a mark stands for, lowercase inside the span and
  // spanTitle frames. `stepDetails.kind.*` is the capitalized word for the
  // inspector's heading: merging the two would change English labels.
  'trajectory.kind.user': 'user',
  'trajectory.kind.assistant': 'assistant',
  'trajectory.kind.tool': 'tool',
  'trajectory.kind.event': 'event',
  // The names the trajectory gives a step itself. A tool's own name, an event
  // type or a protocol method is shown as recorded instead.
  'trajectory.label.user': 'User message',
  // A message the owner sent into the running turn with Steer now.
  'trajectory.label.steer': 'Steer message',
  'trajectory.label.assistant': 'Assistant message',
  'trajectory.label.thinking': 'Thinking',
  'trajectory.label.subagent': 'Subagent message',
  'trajectory.label.emptyAssistant': 'Empty assistant record',
  'trajectory.label.toolResult': 'Tool result',
  'trajectory.label.runtimeRecords': 'Runtime records',
  // Codex's shell command, which it records as `commandExecution`.
  'trajectory.label.shell': 'Shell',
  // A call whose record names no tool.
  'trajectory.label.unnamedTool': 'tool',
  // The step that ends an attempt with failed tool calls: how its run ended,
  // from the turn's row, or what it counts while the row does not say.
  'trajectory.label.runCompleted': 'Completed',
  'trajectory.label.runFailed': 'Failed',
  'trajectory.label.runStopped': 'Stopped by you',
  'trajectory.label.runCancelled': 'Cancelled',
  'trajectory.label.toolErrors': 'Tool errors',
  // The count beside it: calls a completed run went on past, or calls that failed.
  'trajectory.outcome.recovered.one': '{count} recovered tool error',
  'trajectory.outcome.recovered.other': '{count} recovered tool errors',
  'trajectory.outcome.failedCalls.one': '{count} tool call failed',
  'trajectory.outcome.failedCalls.other': '{count} tool calls failed',
  // A step's type: the overview's lane, the chip that keeps it, and the badge
  // of its rows (user, assistant, tool) share these names.
  'trajectory.lane.input': 'User',
  'trajectory.lane.model': 'Assistant',
  'trajectory.lane.tools': 'Tools',
  'trajectory.lane.other': 'Other',
  'trajectory.laneSteps': 'Steps on this lane: {count}',
  'trajectory.modelLaneTime':
    'Each bar runs from the record the model answered to its last output, as the platform received them',
  'trajectory.search': 'Search steps',
  'trajectory.source': 'Show steps from',
  'trajectory.allAgents': 'All agents',
  'trajectory.inRange': '{count} of {total} · Clear',
  'trajectory.matching': '{count} of {total}',
  // Read to screen readers before a dimmed row beside a match.
  'trajectory.contextRow': 'Context, not a match: ',
  'trajectory.newSteps.one': '{count} new step',
  'trajectory.newSteps.other': '{count} new steps',
  'trajectory.downloadLogTitle': 'Save every event of this task as an .ndjson file',
  'trajectory.runDetails': 'Run details ›',
  'trajectory.delegated': '↳ Subagent',
  'trajectory.delegatedTitle': 'Activity recorded from a delegated agent',
  // The mark of a message sent into the running turn, in the step list and on
  // its bubble in Chat. The step is the agent's step it arrived during, as the
  // trajectory numbers the turn's steps.
  'trajectory.steer': 'Steer',
  'trajectory.steerDuringStep': 'Steer · during step {step}',
  'trajectory.steerTitle': 'Sent while the turn ran',
  'trajectory.steerDuringStepTitle':
    "Sent while the turn ran. It arrived during step {step} of the turn's trajectory.",
  // Who a step came from; the badge capitalizes it.
  'trajectory.actor.user': 'user',
  'trajectory.actor.assistant': 'assistant',
  'trajectory.actor.tool': 'tool',
  'trajectory.actor.context': 'context',
  'trajectory.actor.system': 'system',
  'trajectory.actor.runtime': 'runtime',
  'trajectory.actor.workspace': 'workspace',
  'trajectory.generatingText': 'Generating…',
  'trajectory.noText': '(no text recorded)',
  // A task-list call's row, in place of its arguments as JSON.
  'trajectory.task.created': 'Added to-do · {subject}',
  'trajectory.task.createdNumbered': 'Added to-do #{id} · {subject}',
  'trajectory.task.movedTo': 'To-do #{id} → {status}',
  'trajectory.task.updated': 'Updated to-do #{id}',
  'trajectory.task.list.one': 'Wrote {count} to-do · {done} done',
  'trajectory.task.list.other': 'Wrote {count} to-dos · {done} done',
  'trajectory.task.status.pending': 'Pending',
  'trajectory.task.status.inProgress': 'In progress',
  'trajectory.task.status.completed': 'Done',
  'trajectory.task.status.deleted': 'Removed',
  // A to-do's steps under one header. The unnamed one's words were not recorded.
  'trajectory.section.unnamed': 'To-do {id}',
  'trajectory.section.failed': '{count} failed',
  // Calls of one tool in a row, by one message, folded under one line.
  'trajectory.group.calls': '{count} calls',
  // With a search or filter on: the section's steps that match it.
  'trajectory.section.matching': '{count} of {total} steps',
  // Beside To-dos, above the checklist below a run's prompt.
  'trajectory.plan.done': '{done} of {total} done',
  // The card a run with to-dos ends with, under the outcome's name.
  'trajectory.outcomeCard.region': 'Run outcome',
  'trajectory.outcomeCard.finalMessage': 'Final message',
  'trajectory.outcomeCard.lastMessage': 'Last message',
  'trajectory.outcomeCard.showMore': 'Show more',
  'trajectory.outcomeCard.showLess': 'Show less',
  'trajectory.outcomeCard.openStep': 'Open step ›',
  // An assistant step that wrote no text and only made calls.
  'trajectory.callsOnly.one': 'Called a tool',
  'trajectory.callsOnly.other': 'Called {count} tools',
  'trajectory.noOutput': '(no output)',
  'trajectory.failed': 'Failed',
  // A call whose runtime answered that it had nothing to do, such as an edit
  // that would change nothing: no failure, so it is said in grey.
  'trajectory.skipped': 'Skipped',
  'trajectory.generating': 'Generating',
  'trajectory.waiting': 'Waiting',
  'trajectory.noSubagentSteps': 'No steps were recorded for this subagent.',
  'trajectory.noSteps':
    'No execution steps recorded yet. Runtime records for a run are in Run details.',
  'trajectory.noMatch': 'No step matches “{query}”.',
  // The chips above the list, which keep failed steps or one lane, beside the
  // search. A lane's chip has the lane's name.
  'trajectory.filter.label': 'Show only',
  'trajectory.filter.errors': 'Errors',
  // The Other chip's and lane's tooltip, which says what it holds.
  'trajectory.filter.otherTitle':
    'Run outcomes, runtime events and recorded context: every step that is not a message from you, an assistant step or a tool call',
  'trajectory.noFilterMatch': 'No step matches this filter.',
  // What `c` copies, in the `stepDetails.copied` frame.
  'trajectory.stepRecords': 'Step records',
  // The Trajectory tab's single keys, listed by `?` and in Settings.
  'trajectory.keys.title': 'Keyboard shortcuts',
  'trajectory.keys.note':
    'These keys work in the Trajectory tab while focus is outside a text field.',
  'trajectory.keys.off': 'Single-key shortcuts are off. Of these keys, only Esc works.',
  'trajectory.keys.turnOn': 'Change this in Settings',
  'trajectory.keys.nextStep': 'Next step',
  'trajectory.keys.previousStep': 'Previous step',
  'trajectory.keys.nextRun': 'First step of the next run',
  'trajectory.keys.previousRun': 'First step of the previous run',
  'trajectory.keys.nextError': 'Next failed step',
  'trajectory.keys.search': 'Search steps',
  'trajectory.keys.filterErrors': 'Show only errors, or all steps',
  'trajectory.keys.filterTools': 'Show only tools, or all steps',
  'trajectory.keys.filterAssistant': 'Show only the assistant, or all steps',
  'trajectory.keys.toggleSection': 'Open or fold the to-do’s steps',
  'trajectory.keys.toggleSections': 'Open or fold every to-do’s steps',
  'trajectory.keys.showChat': 'Show Chat, from any tab',
  'trajectory.keys.showTrajectory': 'Show Trajectory, from any tab',
  'trajectory.keys.showContext': 'Show Context, from any tab',
  'trajectory.keys.copyStep': 'Copy the selected step’s records',
  'trajectory.keys.help': 'Show these shortcuts',
  'trajectory.keys.close': 'Close',
  'trajectory.keys.escape': 'Close this list, then the step details',
  // Said once the page has read every step and none matches the address's step link.
  'trajectory.linkMissing': 'The linked step is not in this task.',
  'trajectory.time.title': 'Time breakdown',
  'trajectory.time.none': 'Timing not recorded yet.',
  // The one length of a conversation's runs, which Context and the line under
  // the composer show too, under Run details' name for a run's length. Tool
  // time and other work are its parts.
  'trajectory.time.execution': 'Elapsed',
  'trajectory.time.tools': 'Using tools',
  'trajectory.time.other': 'Other work',
  // The parts of Elapsed, in the folded overview's tooltip.
  'trajectory.time.split': 'Using tools {tools} · Other work {other}',
  'trajectory.time.approximate':
    'Some tool calls are timed from messages, including event-processing delay.',
  'trajectory.time.partial':
    'This total leaves out runs that are not loaded and attempts with no recorded time.',
  'trajectory.time.unavailable': '— means not available: some attempt has no usable time for it.',
  'trajectory.time.noTime': 'Not available: no loaded run has a recorded time.',
  'trajectory.time.live': 'Elapsed counts up while a run is going.',
  'trajectory.time.byAttempt': 'By run and attempt ({count})',
  'trajectory.time.turnAttempt': 'Run / attempt',

  'stepDetails.title': 'Step details',
  'stepDetails.gone': 'This step is no longer in the stored trajectory.',
  'stepDetails.heading': '{kind} · Run {turn} · Step {step}',
  'stepDetails.kind.user': 'User',
  'stepDetails.kind.assistant': 'Assistant',
  'stepDetails.kind.tool': 'Tool',
  'stepDetails.kind.event': 'Event',
  'stepDetails.hiddenBySearch': 'This step does not match the current search.',
  'stepDetails.clearSearch': 'Clear search',
  'stepDetails.hiddenByFilter': 'This step does not match the {filter} filter.',
  'stepDetails.clearFilter': 'Show all steps',
  'stepDetails.delegatedBy': 'Delegated by',
  'stepDetails.toolStep': '{tool} · Step {step}',
  'stepDetails.close': 'Close details',
  'stepDetails.closeTitle': 'Close details (Esc)',
  'stepDetails.copyLink': 'Copy link to step',
  // What Copy link copies, in the `stepDetails.copied` frame.
  'stepDetails.stepLink': 'Step link',
  'stepDetails.runTurn': 'Run {turn}',
  'stepDetails.runDetails': 'Run details',
  'stepDetails.resize': 'Resize step details',
  'stepDetails.views': 'Step detail views',
  'stepDetails.tab.summary': 'Summary',
  'stepDetails.tab.raw': 'Raw',
  'stepDetails.tab.systemPrompt': 'System prompt',
  'stepDetails.tab.tools': 'Tools',
  'stepDetails.tab.overview': 'Overview',
  'stepDetails.tab.usage': 'Usage',
  'stepDetails.preview': 'Preview',
  'stepDetails.payload': 'Payload',
  'stepDetails.result': 'Result',
  'stepDetails.timing': 'Timing',
  'stepDetails.arguments': 'Arguments',
  'stepDetails.outputSoFar': 'Output so far',
  'stepDetails.records': 'Records',
  'stepDetails.event': 'Event',
  'stepDetails.userInput': 'User input',
  'stepDetails.inputOnTurn': 'This input is recorded on the run, rather than as a runtime event.',
  'stepDetails.eventType': 'Event type',
  'stepDetails.status': 'Status',
  'stepDetails.recordedAt': 'Recorded at',
  'stepDetails.seq': 'Seq',
  'stepDetails.attempt': 'Attempt',
  'stepDetails.attemptId': 'Attempt ID',
  'stepDetails.notRecorded': 'Not recorded',
  'stepDetails.state.completed': 'Completed',
  'stepDetails.state.failed': 'Failed',
  'stepDetails.state.skipped': 'Skipped',
  'stepDetails.state.waiting': 'Waiting for result',
  'stepDetails.state.cancelled': 'Cancelled',
  'stepDetails.state.recorded': 'Recorded',
  'stepDetails.state.unknown': 'Unknown',
  'stepDetails.state.notRecorded': 'Not recorded',
  'stepDetails.openTab': 'Open tab',
  'stepDetails.copy': 'Copy',
  'stepDetails.copied': '{what} copied',
  'stepDetails.copyFailed': 'Could not copy the {what}',
  'stepDetails.download': 'Download',
  'stepDetails.nothingRecorded': 'Nothing was recorded.',
  'stepDetails.unrenderable': 'This value could not be rendered.',
  'stepDetails.truncated':
    'Truncated by the platform. What is shown is everything that was stored, not the complete original payload.',
  'stepDetails.truncatedAt':
    'Truncated by the platform at {size}. What is shown is everything that was stored, not the complete original payload.',
  'stepDetails.noOutput': 'Tool completed with no output.',
  'stepDetails.ansiStripped':
    'Terminal control sequences were removed; the text is what the tool printed.',
  'stepDetails.partialOutput': 'Recorded output so far; no final result was recorded.',
  'stepDetails.waitingResult': 'Waiting for result…',
  'stepDetails.noResult': 'Result was not recorded.',
  'stepDetails.started': 'Started',
  'stepDetails.duration': 'Duration',
  'stepDetails.finished': 'Finished',
  'stepDetails.timingSource': 'Timing source',
  'stepDetails.hooks': 'Tool execution hooks',
  'stepDetails.sessionTimestamps': 'Agent session timestamps',
  'stepDetails.hookNote':
    'The duration comes from the sandbox hooks that bracket the call. The exact start and finish boundaries are not exposed here.',
  'stepDetails.ambiguousNote':
    'The records for this call disagree, so no measurement is attributed to it: not the sandbox timing and not the interval between the stored records.',
  'stepDetails.noWindowNote': 'No evidence for this call’s execution window was recorded.',
  'stepDetails.previewOnly':
    'Only a one-line preview of the arguments was stored for this call; the complete argument object was not recorded.',
  'stepDetails.noPayload': 'Payload was not recorded.',
  'stepDetails.exitCode': 'Exit code',
  'stepDetails.duplicateResult':
    'More than one result was stored for this call, so the pairing is not verified and neither a status nor a duration is claimed.',
  'stepDetails.attemptRunning': 'This call was issued on an attempt that is still running.',
  'stepDetails.attemptEnded':
    'The attempt that issued this call has ended without storing a result.',
  'stepDetails.tool': 'Tool',
  'stepDetails.hierarchy': 'Hierarchy',
  'stepDetails.assistantMessage': 'Assistant message ›',
  'stepDetails.step': 'Step {step}',
  'stepDetails.duplicateCall':
    'This call id was stored more than once in the same attempt. Every record is kept, and the pairing below is not verified.',
  'stepDetails.duplicateResultKept':
    'More than one result was stored for this call. Every record is kept, so neither the status nor the duration above is claimed.',
  'stepDetails.thinking': 'Thinking (recorded)',
  'stepDetails.noContentStep': 'No message content was recorded for this step.',
  'stepDetails.noContent': 'No message content was recorded.',
  'stepDetails.toolCalls': 'Tool calls',
  'stepDetails.storedNote':
    'This is the content the platform stored. A runtime may keep only some of the response blocks, so this is not a claim to reproduce the complete model output.',
  'stepDetails.composedOf.one': '{count} stored record compose this step.',
  'stepDetails.composedOf.other': '{count} stored records compose this step.',
  'stepDetails.copyAll': 'Copy all',
  'stepDetails.rawNote':
    'These are the events the control plane stored after the runtime normalized them. When the raw provider response was not kept, this cannot show it.',
  'stepDetails.source': 'Source',
  'stepDetails.outputTokens': 'Output tokens',
  'stepDetails.reasoningTokens': 'Reasoning tokens',
  'stepDetails.contentTokens': 'Content tokens',
  'stepDetails.usageSource': 'Usage source',
  'stepDetails.runtimeReport': 'Runtime report',
  'stepDetails.thinkingBlocks.one': '{count} recorded thinking block — open Preview to read them.',
  'stepDetails.thinkingBlocks.other':
    '{count} recorded thinking blocks — open Preview to read them.',
  'stepDetails.noHarness': 'This step recorded no harness report.',
  'stepDetails.noTools': 'The runtime named no tools.',
  'stepDetails.toolsReported': 'Names the CLI listed ({count})',
  'stepDetails.toolsTruncated.one':
    'The platform stored the first {count} tool name. The runtime reported more, and the rest were not kept.',
  'stepDetails.toolsTruncated.other':
    'The platform stored the first {count} tool names. The runtime reported more, and the rest were not kept.',
  'stepDetails.mcpServers': 'MCP servers reported',
  'stepDetails.toolsNote':
    'These are the names the CLI listed when it started: its whole menu, not the tools this turn used. The platform does not check that each one can work in this sandbox, and the CLI does not report what each tool accepts, so no argument or schema is shown here.',
  'stepDetails.systemPromptNote':
    'The runtime builds its system prompt inside the CLI and does not report it, so the platform holds none to show. What the CLI did report about the session it started is below.',
  'stepDetails.runtimeVersion': 'Runtime version',
  'stepDetails.model': 'Model',
  'stepDetails.permissionMode': 'Permission mode',
  'stepDetails.permissionNote':
    "The permission mode is the CLI's own statement of what it ran under. The platform asks for bypassPermissions because the sandbox, not an interactive prompt, is the boundary.",

  'runDetails.summary': 'Run {number} summary',
  'runDetails.notRecorded': 'Status not recorded',
  'runDetails.elapsed': 'Elapsed',
  'runDetails.failureMissing':
    'The run stopped before it could finish. No failure details were recorded.',
  'runDetails.followUp': 'Review these details before sending a follow-up to try again.',
  'runDetails.signInRequired':
    'This task’s agent is not signed in. Sign in from the failed message or from the task’s Terminal tab.',
  'runDetails.stoppedFollowUp': 'Send a follow-up to continue from any saved intermediate changes.',
  'runDetails.contextLost':
    'This task’s agent session was lost, so it can’t take more messages. You can review its messages and available files, or continue in a new task.',
  'runDetails.repositoryLimit':
    'A follow-up would fail the same way. Ask an admin to raise the repository import limit, or use a smaller repository.',
  'runDetails.siteMisconfigured':
    'An admin needs to finish setting up the site before you try another run.',
  'runDetails.restart': 'Restart in a new task',
  'runDetails.restarting': 'Restarting…',
  'runDetails.restartFailed': 'Could not restart in a new task',
  'runDetails.loadUsageFailed': 'Could not load usage',
  'runDetails.loadingUsage': 'Loading usage…',
  'runDetails.noUsage': 'Usage was not recorded.',
  'runDetails.usageTitle': 'Run {number} usage',
  'runDetails.cost': 'Cost',
  'runDetails.reported': 'Reported by the runtime',
  'runDetails.inputTokens': 'Input tokens',
  'runDetails.inputRaw': 'Input, as the agent counted it',
  'runDetails.cacheRead': 'Cache read',
  'runDetails.cacheWrite': 'Cache write',
  'runDetails.usageNote':
    'The runtime counters are the harness’ own report and can differ from your provider’s bill.',
  'runDetails.events.one': '{count} stored event for Run {number}, grouped by attempt.',
  'runDetails.events.other': '{count} stored events for Run {number}, grouped by attempt.',
  'runDetails.noEvents': 'This run stored no events.',
  'runDetails.attemptEvents.one': 'Attempt {attempt} · {count} event',
  'runDetails.attemptEvents.other': 'Attempt {attempt} · {count} events',
  'runDetails.attemptIdEvents.one': 'Attempt ID {id} · {count} event',
  'runDetails.attemptIdEvents.other': 'Attempt ID {id} · {count} events',
  'runDetails.exportNote':
    'This export covers Run {number} only. The Download log button above the trajectory list exports the whole task.',
  'runDetails.runtime': 'Runtime',
  'runDetails.reasoning': 'Reasoning effort',
  'runDetails.attempts': 'Attempts',
  'runDetails.noContinuity': 'continuity not recorded',
  'runDetails.continuityTip':
    'Continuity: how this attempt picked up the chat’s agent session. hot: the agent process was still running and took the message. warm_native: the agent was started again and reopened its saved session. Not recorded: the attempt reported neither, as on a chat’s first run.',
  'runDetails.noContext': 'context not recorded',
  'runDetails.noDuration': 'duration not recorded',
  'runDetails.workspace': 'Workspace',
  'runDetails.openDiff': 'Open current Git diff',
  'runDetails.diffNote':
    'The workspace diff is the current shared workspace, not this run’s changes.',
  'runDetails.openDraftPr': 'Open draft pull request',
};
