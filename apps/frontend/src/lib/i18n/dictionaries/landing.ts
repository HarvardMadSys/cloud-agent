// The signed-out home page, and the drawing of the app it plays. The site's
// footer and its page-not-found, which anyone can reach, come with it.

import { notFoundEn } from './notFound';
import { siteFooterEn } from './siteFooter';

export const landingEn = {
  ...siteFooterEn,
  ...notFoundEn,
  'landing.nav': 'Account',
  'landing.signIn': 'Sign in',
  'landing.signUp': 'Sign up',
  'landing.signupHint': 'After you sign up, an admin reviews your request.',
  'landing.kicker': 'A cloud workspace for coding agents',
  'landing.titleLead': 'Agents learn.',
  'landing.titleAccent': 'So do you.',
  // One sentence around a link to the course: before it, the link, after it.
  // Each part carries its own spacing, since Chinese puts none around the link.
  'landing.ledeBefore':
    'Give coding agents real tasks in a cloud sandbox. They remember what you teach them, and your portrait helps you ask better, with lessons from ',
  'landing.ledeLink': 'Harvard CS2680',
  'landing.ledeAfter': '.',
  'landing.seeItWork': 'See it work',
  'landing.flowLabel': 'One task, from idea to review',
  'landing.flow1': 'Give it a task',
  'landing.flow2': 'Follow the work',
  'landing.flow3': 'Review the result',
  'landing.examplesLabel': 'Watch a feature',
  'landing.featureMemory': 'Auto-memory',
  'landing.featureMemoryDetail': 'Say a rule once. Every later task follows it.',
  'landing.featureAgentability': 'Agentability',
  'landing.featureAgentabilityDetail': 'See what your requests keep leaving out.',
  'landing.demoLabel':
    'The Cloud Agent workspace: a task list, a conversation with the agent, and the changes it made',
  'landing.agentsLabel': 'Supported agents',
  'landing.agentsTitle': 'Five agents. One memory.',
  'landing.agentsDetail':
    'The real CLIs, each with its own tools and sessions. Teach one a rule and the other four pick it up too.',
  'landing.continueEyebrow': 'Start from anywhere',
  'landing.continueTitleLead': 'Close the tab.',
  'landing.continueTitleTail': 'Keep the sandbox.',
  'landing.continueLede':
    'Every conversation gets its own sandbox, and it sticks around: your files, whatever you installed and the agent’s session. Nothing times out, so you can come back days later, from any device, and pick up where you left off.',
  'landing.continueModes': 'Follow up or fork',
  'landing.followUp': 'Follow up',
  'landing.fork': 'Explore in parallel',
  'landing.followNote':
    'Your files, installed dependencies and the agent’s own session are all still there. You don’t have to explain everything again.',
  'landing.forkNote':
    'Start a second conversation in the same workspace. Each one gets its own agent, but they work on the same files and Git repo rather than copies.',
  'landing.workspaceKept': 'sandbox kept',
  'landing.firstTask': 'The first task',
  'landing.firstTaskText': 'Add regression tests for CSV exports.',
  'landing.nextMessage': 'Your next message',
  'landing.nextMessageText': 'Great. Now cover the XLSX export too.',
  'landing.secondConversation': 'A second conversation',
  'landing.secondConversationText': 'Review the CSV changes for edge cases.',
  'landing.sameFiles': 'Same files',
  'landing.sameEnvironment': 'Same environment',
  'landing.sameSession': 'Same agent session',
  'landing.sharedFiles': 'Shared files',
  'landing.sharedRepo': 'Shared Git repo',
  'landing.ownAgent': 'Its own agent',
  'landing.learnTitleLead': 'Say it once.',
  'landing.learnTitleTail': 'It remembers.',
  'landing.learnLede':
    'Tell an agent how you like things done and it saves that as a memory, then keeps it up to date. Every task after that starts with your memories, whichever of the five agents picks it up.',
  'landing.learnMemory': 'Memory that looks after itself',
  'landing.learnMemoryDetail':
    'As you work, agents note the rules worth keeping. When a rule changes they update it instead of piling up near-duplicates, and when space runs low they archive the ones used least recently. You can edit, delete or restore any of them yourself.',
  'landing.learnMemoryRule1': 'Run make check before every commit',
  'landing.learnMemoryRule2': 'Reply in Chinese',
  'landing.learnMemoryRule3': 'Use pnpm, not npm',
  'landing.learnMemorySaved': 'saved',
  'landing.learnMemoryArchived': 'archived',
  'landing.learnContext': 'Your memories, in every request',
  'landing.learnContextDetail':
    'On an agent with memory, each task starts with your memories and the repository’s, placed ahead of your request, so even a one-line ask comes with the full picture. If your request says otherwise, your request wins.',
  'landing.learnContextMemory': 'memory',
  'landing.learnContextRequest': 'request',
  'landing.learnRewrite': 'A draft becomes a full prompt',
  'landing.learnRewriteDetail':
    'Rewrite prompt expands a quick draft into a proper prompt, with an objective, requirements and success criteria, and it won’t make up facts to fill the gaps. You read it over before anything runs.',
  'landing.learnPromptDraft': 'add csv export tests',
  'landing.learnPromptRewrite': 'Rewrite prompt',
  'landing.learnPromptObjective': 'Objective',
  'landing.learnPromptCriteria': 'Success criteria',
  'landing.agentabilityTitleLead': 'Get better at',
  'landing.agentabilityTitleTail': 'directing agents.',
  'landing.agentabilityLede':
    'Agents do their best work when you give them the whole picture. Drawing on lessons from Harvard CS2680, your portrait points out what your requests tend to leave out.',
  'landing.learnPortrait': 'A portrait that coaches you',
  'landing.learnPortraitDetail':
    'The portrait on your homepage shows the kinds of work you do most. It also reads your recent requests and suggests what to add next time, like a way to check success or the steps to reproduce a bug.',
  'landing.learnPortraitArea1': 'Testing',
  'landing.learnPortraitArea2': 'Backend and APIs',
  'landing.learnPortraitTip': 'Make success explicit',
  'landing.learnPortraitTipReason': '4 recent change requests had no clear success checks.',
  'landing.freeEyebrow': 'Free to start',
  'landing.freeTitleLead': 'Free sandboxes.',
  'landing.freeTitleTail': 'Free LLM inference.',
  'landing.freeLede':
    'All you need is a browser and a repository. The deployment supplies the sandbox, and if it offers models, the inference too.',
  'landing.freeSandbox': 'No machine to set up',
  'landing.freeSandboxDetail':
    'Tasks run in a sandbox on the deployment’s servers, with your repository already checked out. There’s nothing to install, rent or babysit.',
  'landing.freeSandboxReady': 'sandbox ready',
  'landing.freeSandboxHost': 'Runs on',
  'landing.freeSandboxHostValue': 'the deployment’s servers',
  'landing.freeSandboxCost': 'Cost',
  'landing.freeSandboxCostValue': 'free',
  'landing.freeModel': 'No API key needed',
  'landing.freeModelDetail':
    'Where the deployment provides models, your tasks can use them for free. Want a different model? Add your own key any time.',
  'landing.freeModelPick': 'Pick a model',
  'landing.freeModelProvided': 'Provided by the deployment',
  'landing.freeModelFree': 'free',
  'landing.freeModelOwnKey': 'Your own API key',
  'landing.freeModelOptional': 'optional',
  'landing.closingTitle': 'What’s next on your list?',
  // Non-breaking spaces keep each step whole on a phone: the line breaks only after an arrow.
  'landing.closingSteps':
    'Create\u00a0an\u00a0account\u00a0→ get\u00a0approved\u00a0→ give\u00a0an\u00a0agent\u00a0a\u00a0task',
  'landing.closingStepsSignIn':
    'Sign\u00a0in\u00a0→ pick\u00a0an\u00a0agent\u00a0→ give\u00a0it\u00a0a\u00a0task',

  'landing.demo.newTask': 'New task',
  'landing.demo.searchTasks': 'Search tasks',
  'landing.demo.projects': 'Projects',
  'landing.demo.emptyTitle': 'What should the agent do?',
  'landing.demo.suggestions': 'Suggestions for your next request',
  'landing.demo.working': 'Working…',
  'landing.demo.workedFor': 'Worked for {time}',
  'landing.demo.notInPr': 'Changes not in the PR yet.',
  'landing.demo.createPr': 'Create PR',
  'landing.demo.viewPr': 'View PR',
  'landing.demo.opening': 'Opening…',
  'landing.demo.prOpened': 'Draft PR #{number} opened',
  'landing.demo.placeholder': 'Message or run a task, / commands, @ files or sessions',
  // The app's own words for Rewrite prompt at work (`rewrite.generating`, `rewrite.applied`).
  'landing.demo.rewriting': 'Rewriting…',
  'landing.demo.rewriteApplied': 'Prompt rewritten. Review it before sending.',
  'landing.demo.review': 'Review',
  'landing.demo.changes': 'Changes',
  'landing.demo.files': 'Files',
  'landing.demo.terminal': 'Terminal',
  'landing.demo.views': 'Workspace views',
  'landing.demo.agent': 'Agent',
  'landing.demo.running': 'Running in its own sandbox',
  'landing.demo.closeTab': 'You can close this tab.',
  'landing.demo.ready': 'Ready for review',
  'landing.demo.draftPr': 'Draft pull request #{number}',
  'landing.demo.fileCount': '{count} files',
  'landing.demo.checksRunning': 'checks running',
  'landing.demo.checksPassed': 'checks passed',
  'landing.demo.watchMerge': 'Watch PR and merge',
  'landing.demo.myKey': '{model} · My key',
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
  'landing.demo.memory.caption1': 'The task includes a rule: run make check before every commit.',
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
    'Your portrait’s tip asks for a success check. Rewrite prompt adds it to the draft.',
  // Names the agents the two examples run on (`demoScript.ts`).
  'landing.demo.agentability.caption2':
    'OpenCode runs make check without being asked, because the rule Claude Code saved applies to every agent.',
  'landing.demo.agentability.caption3':
    'The tests confirm the success check that the rewritten prompt asked for.',
} as const;
