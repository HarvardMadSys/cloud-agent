// The signed-out home page, and the drawing of the app it plays. The site's
// footer, its page-not-found and the names pages give themselves in the
// browser's tab are in `./siteFooter.ts`, `./notFound.ts` and
// `./pageTitles.ts`.

export const landingEn = {
  'landing.nav': 'Account',
  'landing.signIn': 'Sign in',
  'landing.signUp': 'Sign up',
  'landing.signupHint': 'An admin reviews access after sign-up.',
  // The headline's two halves. The first carries the space between them,
  // since Chinese puts none there.
  'landing.titleLead': 'Coding agents, ',
  'landing.titleTail': 'a click away.',
  'landing.lede':
    'No setup, and no machine to keep running. Give an agent a task from any browser, and it works in its own cloud sandbox.',
  'landing.seeItWork': 'See it work',
  'landing.flowLabel': 'One task, from idea to review',
  'landing.flow1': 'Give it a task',
  'landing.flow2': 'Follow the work',
  'landing.flow3': 'Review the result',
  'landing.examplesLabel': 'Watch a feature',
  'landing.featureMemory': 'Auto-memory',
  'landing.featureMemoryDetail': 'Say a rule once. Every later task follows it.',
  'landing.featureAgentability': 'Agentability',
  'landing.featureAgentabilityDetail': 'Your portrait tells you what your requests miss.',
  'landing.demoLabel':
    'The {app_name} workspace: a task list, the chat with the agent, and the changes it made',
  'landing.agentsLabel': 'Supported agents',
  'landing.agentsTitleLead': 'Eight agents.',
  'landing.agentsTitleTail': 'One workspace.',
  'landing.agentsDetail': 'Real CLIs, with their own tools and sessions. Pick one for each task.',
  'landing.continueTitleLead': 'Close the tab.',
  'landing.continueTitleTail': 'Keep the sandbox.',
  'landing.continueLede':
    'Each task keeps its own sandbox: the workspace, what you installed and the agent’s own session. No timeout deletes it, so you can come back days later, from any device, and carry on.',
  'landing.learnTitleLead': 'Say it once.',
  'landing.learnTitleTail': 'It remembers.',
  'landing.learnLede':
    'Agents save your rules as memories and keep them current. Every later task starts with them, on any of the five agents that share memory.',
  'landing.agentabilityTitleLead': 'Get better at',
  'landing.agentabilityTitleTail': 'directing agents.',
  // One sentence around a link to the course: before it, the link, after it.
  // Each part carries its own spacing, since Chinese puts none around the link.
  'landing.agentabilityLedeBefore':
    'Agents do their best work on complete requests. Drawing on lessons from ',
  'landing.courseLink': 'Harvard CS2680',
  'landing.agentabilityLedeAfter': ', your portrait shows what yours leave out.',
  'landing.freeTitleLead': 'Free sandboxes.',
  'landing.freeTitleTail': 'Free LLM inference.',
  'landing.freeLede':
    'Bring a browser and a repository. The deployment brings the sandbox and, where it provides models, the inference too.',
  'landing.closingTitle': 'What’s next on your list?',
  'landing.acknowledgementsTitle': 'With thanks for the support of',

  // Words the demo's window shares with the app it draws.
  'landing.learnMemorySaved': 'saved',
  'landing.learnMemoryRule1': 'Run make check before every commit',
  'landing.learnPortraitTip': 'Make success explicit',
  'landing.learnPortraitTipReason': '4 recent change requests had no clear success checks.',
  'landing.learnPromptRewrite': 'Improve prompt',
  'landing.demo.newTask': 'New task',
  'landing.demo.projects': 'Projects',
  'landing.demo.emptyTitle': 'What shall we build?',
  'landing.demo.suggestions': 'Suggestions for your next request',
  'landing.demo.working': 'Working…',
  'landing.demo.prOpened': 'Draft PR #{number} opened',
  'landing.demo.archived': 'Archived',
  'landing.demo.chat': 'Chat',
  'landing.demo.trajectory': 'Trajectory',
  'landing.demo.context': 'Context',
  'landing.demo.git': 'Git',
  'landing.demo.environment': 'Environment',
  'landing.demo.refresh': 'Refresh',
  'landing.demo.diff': 'Diff',
  'landing.demo.commits': 'Commits',
  'landing.demo.changedFiles': '{count} changed files',
  'landing.demo.jumpToFile': 'Jump to a file',
  'landing.demo.viewChanges': 'View changes',
  'landing.demo.viewExecution': 'View execution',
  'landing.demo.openPr': 'Open PR',
  'landing.demo.effortAuto': 'Auto',
  // What the task's owner asks for once the run has ended.
  'landing.demo.askPr': 'Open a draft pull request.',
  // The new-task page's line and box, its bar, and the task's state
  // (`newTask.ts`, `composer.ts`, `conversation.ts`, `modelSources.ts`).
  'landing.demo.emptyLede': 'Describe it. The agent does the work in its own sandbox.',
  'landing.demo.describe': 'Describe a task',
  'landing.demo.branch': 'Branch',
  'landing.demo.run': 'Run',
  'landing.demo.connection': 'Your connection',
  'landing.demo.clarify': 'Ask clarification questions first',
  'landing.demo.revert': 'Revert',
  'landing.demo.running': 'Running',
  'landing.demo.done': 'Done',
  'landing.demo.you': 'You',
  'landing.demo.placeholder': 'Add a message for the agent, / for commands',
  // The app's own words for Improve prompt at work
  // (`rewrite.generating`, `rewrite.applied`).
  'landing.demo.rewriting': 'Improving…',
  'landing.demo.rewriteApplied': 'Prompt improved. Review it before sending.',
  'landing.demo.review': 'Review',
  'landing.demo.changes': 'Changes',
  'landing.demo.files': 'Files',
  'landing.demo.terminal': 'Terminal',
  'landing.demo.views': 'Workspace views',
  'landing.demo.checksRunning': 'checks running',
  'landing.demo.checksPassed': 'checks passed',
  'landing.demo.watchMerge': 'Watch PR and merge',
  'landing.demo.stepFailed': '{count} failed',
  'landing.demo.stepPassed': '{count} passed',
  'landing.demo.callers': '{count} callers',
  'landing.demo.sidebarTask1': 'Fix flaky login spec',
  'landing.demo.sidebarTask2': 'Upgrade to Next 15',
  'landing.demo.sidebarTask3': 'Profile the solver loop',
  'landing.demo.sidebarTask4': 'Port configs to TOML',
  'landing.demo.memory.title': 'Add CSV export tests',
  'landing.demo.memory.prompt':
    'Add tests for the CSV export, including empty files. Always run make check before you commit.',
  'landing.demo.memory.answer':
    'An empty file dropped the header row. Fixed in `csv.ts`, and `make check` passes. I saved your rule as a memory for later tasks.',
  'landing.demo.memory.caption1': 'The task states a rule: run make check before every commit.',
  'landing.demo.memory.caption2': 'It saves the rule as a memory, then follows it.',
  'landing.demo.memory.caption3':
    'Review the diff and open a draft PR. Later tasks follow the rule too.',
  'landing.demo.agentability.title': 'Share one retry helper',
  'landing.demo.agentability.draft': 'pull the duplicated retry logic into one helper',
  'landing.demo.agentability.prompt':
    'Objective: pull the duplicated retry logic into one shared helper.\nRequirements: every caller keeps its current behavior.\nSuccess criteria: tests show the helper gives up after 3 attempts.',
  'landing.demo.agentability.answer':
    'Three callers now share `withRetry` and behave as before. Tests show it gives up after 3 attempts, and as your memory asks, `make check` passes.',
  'landing.demo.agentability.caption1':
    'Your portrait’s tip asks for a success check. Improve prompt adds it to the draft.',
  // Names the agents the two examples run on (`demoScript.ts`).
  'landing.demo.agentability.caption2':
    'OpenCode runs make check unasked: it follows the rule Claude Code saved.',
  'landing.demo.agentability.caption3':
    'The tests prove the success check the improved prompt asked for.',
} as const;
