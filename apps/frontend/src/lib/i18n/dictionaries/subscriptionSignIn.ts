export const subscriptionSignInEn = {
  'subscription.plan': 'Your {account} plan',
  'subscription.own': 'Your own plan',
  'subscription.planOnly': 'Runs only on your own {account} plan',
  'subscription.signInToUse': 'Sign in to use',
  'subscription.signInAction': 'Sign in',
  'subscription.perTaskSignIn': 'Per-task sign-in',
  'subscription.signedIn': 'Signed in',
  'subscription.notSignedIn': 'Not signed in',
  'subscription.planKept':
    'Signed in: your tasks start with the sign-in kept from an earlier sign-in.',
  'subscription.planOnce':
    'Sign in once here or in a task’s Terminal tab. Your later tasks then start signed in.',
  'subscription.planEach':
    'Per-task sign-in: to follow vendor terms, credentials stay in each task’s sandbox memory only. Sign in after you send.',
  'subscription.planUnknown':
    'If {agent} is not signed in yet, you sign in before it starts, in the task’s Terminal tab.',
  'subscription.modeSignInFirst': 'After you send, sign in on the task’s Terminal tab.',
  'subscription.modeSignInFirstNamed':
    'After you send, sign in to {account} on the task’s Terminal tab.',
  'subscription.modeSignInOrAfterNamed': 'or after you send on the task’s Terminal tab.',
  'subscription.modeSignInOnce': 'Sign in once and your later tasks on {agent} start signed in.',
  'subscription.modeSignInEach':
    'Each {agent} task signs in on its own; credentials never leave the task’s sandbox.',
  'subscription.modeSignedIn': 'Signed in to {account}',
  'subscription.modeLeave': 'Use a model connection instead',
  'subscription.modeLeaveNamed': 'Use {name} instead',
  'subscription.choice': '{model} · your {account} plan',
  'subscription.choiceUnknown': '{model} · your own subscription',
  'subscription.signIn': 'Sign in to {account}',
  'subscription.signInAgain': 'Sign in again',
  'subscription.signInHint':
    'This task runs {agent} on your own {account} plan. The sign-in stays in this task’s sandbox and lasts until the sandbox stops; this service never receives it.',
  'subscription.signInHintKept':
    'Your sign-in runs inside an isolated sandbox with the official {agent} CLI and is kept, encrypted, for your tasks. To have it deleted, forget it under Settings → Models.',
  'subscription.signInKept': 'The sign-in is kept, encrypted, for your other tasks.',
  'subscription.signInOther': 'Follow the steps the terminal shows.',
  'subscription.signInClaude':
    'Open the link the terminal shows, sign in to Claude, and paste the code Claude gives you into the terminal.',
  'subscription.signInCodex':
    'Open the link the terminal shows and enter its code. If ChatGPT refuses, first allow device code sign-in in ChatGPT’s security settings.',
  'subscription.signInGrok':
    'Open the link the terminal shows, sign in to Grok, and enter the code from the terminal.',
  'subscription.signInMuse':
    'Open the link the terminal shows, sign in with your Meta account, and approve the code.',
  'subscription.signInAntigravity':
    'Open the link the terminal shows, sign in with your Google account, and paste the code Google gives you into the terminal.',
  'subscription.guidedDialogSubtitle':
    'Sign in with the official {agent} CLI inside a disposable sandbox so future tasks start connected to your {account} plan.',
  'subscription.guidedStarting': 'Starting {agent} sign-in…',
  'subscription.guidedSaving': 'Saving your {account} sign-in…',
  'subscription.guidedDone': 'Signed in to {account}',
  'subscription.guidedCodeLabel': 'One-time code',
  'subscription.guidedCopy': 'Copy',
  'subscription.guidedCopied': 'Copied',
  'subscription.guidedClose': 'Close',
  'subscription.guidedCancel': 'Cancel',
  'subscription.guidedCopyAndOpen': 'Copy code & open {account} ↗',
  'subscription.guidedOpen': 'Open {account} to sign in ↗',
  'subscription.guidedCodeCopied': 'Code copied to clipboard',
  'subscription.guidedCodexDeviceAuthNote':
    'If ChatGPT refuses device sign-in, enable Device code sign-in in ChatGPT’s Security settings first.',
  'subscription.guidedWaiting': 'Waiting for confirmation in {account}…',
  'subscription.guidedStepOpen': '1. Sign in at {account} and copy the code it shows',
  'subscription.guidedStepPaste': '2. Paste the authorization code from {account}',
  'subscription.guidedPastePlaceholder': 'Paste authorization code…',
  'subscription.guidedSubmit': 'Continue',
  'subscription.guidedSubmitting': 'Sending…',
  'subscription.guidedShowTerminal': 'View terminal output',
  'subscription.guidedHideTerminal': 'Hide terminal output',
  'subscription.guidedStartFailed': 'Could not start sign-in. Try again.',
  'subscription.guidedExitedError':
    '{agent} sign-in did not complete. Check the terminal output and try again.',
  'subscription.guidedSaveFailed': 'Could not save your {account} sign-in. Try again.',
  'conversation.state.signIn': 'Waiting for sign-in',
  'subscription.startTitle': 'Sign in to {account} to start {agent}',
  'subscription.startRuns':
    'Finish signing in in the Terminal tab: your message runs as soon as you are signed in.',
  'subscription.failedTitle': '{agent} is not signed in to {account} in this task',
  'subscription.failedResends': 'Sign in, and your message is sent again once you are signed in.',
  'subscription.failedSendAgain': 'Sign in, then send your message again.',
  'subscription.failedSendAgainFiles':
    'Sign in, then send your message again, attaching its files again.',
  'subscription.resendChanged':
    'You are signed in. Your message was not sent again: the task has moved on since it failed.',
  'subscription.resendFailed':
    'You are signed in, but your message could not be sent again. Send it again.',
  'subscription.keptTitle': 'Your subscriptions',
  'subscription.keptDescription':
    'Run supported agents on your own vendor plan using their official CLIs. Kept sign-ins are encrypted for your tasks and can be forgotten anytime; per-task sign-ins stay only in each task’s sandbox memory.',
  'subscription.keptItem': '{agent} · your {account} plan',
  'subscription.keptItemWithTier': '{agent} · {account} {tier}',
  'subscription.keptItemTierOnly': '{agent} · {tier}',
  'subscription.keptPerTaskNote':
    'Credentials stay only in each task’s sandbox memory (never stored by this service).',
  'subscription.keptNotSignedInNote': 'Sign in once so new {agent} tasks start ready to run.',
  'subscription.keptSignedInNote': 'Encrypted sign-in is synced across your {agent} tasks.',
  'subscription.keptForget': 'Forget',
  'subscription.keptForgetLabel': 'Forget your {account} sign-in for {agent}',
  'subscription.keptForgetFailed': 'The sign-in could not be forgotten. Try again.',
  'subscription.keptNone': 'No sign-ins are kept for your tasks now.',
  'subscription.quotaLeft': '{percent}% left',
  'subscription.quotaPending': 'Quota appears after your first task.',
  'subscription.quotaStatusAllowed': 'Available',
  'subscription.quotaStatusWarning': 'Near limit',
  'subscription.quotaStatusRejected': 'Limit reached',
  'subscription.quotaReset': 'Reset',
  'subscription.quotaResetsSoon': 'Resets in <1m',
  'subscription.quotaResetsInMinutes': 'Resets in {minutes}m',
  'subscription.quotaResetsInHours': 'Resets in {hours}h',
  'subscription.quotaResetsInHoursMinutes': 'Resets in {hours}h {minutes}m',
  'subscription.quotaResetsAt': 'Resets {time}',
  'subscription.quotaUpdatedJustNow': 'Updated just now',
  'subscription.quotaUpdatedMinutes': 'Updated {minutes}m ago',
  'subscription.quotaUpdatedHours': 'Updated {hours}h ago',
  'subscription.quotaUpdatedDays': 'Updated {days}d ago',
  'subscription.quotaBarLabel': '{window} quota: {percent}% remaining',
  'subscription.quotaBarStatusLabel': '{window} quota: {status}',
  'subscription.cooldownTag': 'Limit reached · {reset}',
  'subscription.cooldownNote': 'Limit reached ({reset}).',
  'subscription.quotaLowNote': 'Low remaining quota ({percent}% left).',
  'subscription.quotaNearLimitNote': 'Approaching subscription rate limit.',
} as const;
