export const subscriptionSignInEn = {
  'subscription.plan': 'Your {account} plan',
  'subscription.own': 'Your own plan',
  'subscription.planOnly': 'Runs only on your own {account} plan',
  'subscription.signInToUse': 'Sign in to use',
  'subscription.signedIn': 'Signed in',
  'subscription.planKept':
    'Signed in: your tasks start with the sign-in kept from an earlier task.',
  'subscription.planOnce':
    'Sign in to use: you sign in before {agent} starts, in the task’s Terminal tab. Your later tasks then start signed in.',
  'subscription.planEach':
    'Sign in to use: you sign in before {agent} starts, in the task’s Terminal tab. Each task signs in on its own.',
  'subscription.planUnknown':
    'If {agent} is not signed in yet, you sign in before it starts, in the task’s Terminal tab.',
  'subscription.modeSignInFirst': 'After you send, sign in on the task’s Terminal tab.',
  'subscription.modeSignInFirstNamed':
    'After you send, sign in to {account} on the task’s Terminal tab.',
  'subscription.modeSignInOnce': 'Your later tasks on {agent} then start signed in.',
  'subscription.modeSignInEach': 'Each {agent} task signs in on its own.',
  'subscription.modeSignedIn': 'Signed in to {account}',
  'subscription.modeLeave': 'Use a model connection instead',
  'subscription.modeLeaveNamed': 'Use {name} instead',
  'subscription.choice': '{model} · your {account} plan',
  'subscription.choiceUnknown': '{model} · your own subscription',
  'subscription.signIn': 'Sign in to {account}',
  'subscription.signInHint':
    'This task runs {agent} on your own {account} plan. The sign-in stays in this task’s sandbox and lasts until the sandbox stops; this service never receives it.',
  'subscription.signInHintKept':
    'This task runs {agent} on your own {account} plan. To have the sign-in deleted, forget it under Settings → Models.',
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
  'subscription.keptTitle': 'Sign-ins kept for your tasks',
  'subscription.keptDescription':
    'A sign-in you make inside a task is kept, encrypted, so that your other tasks start signed in. Forget deletes it, and tasks that still hold it drop it when their agent next starts.',
  'subscription.keptItem': '{agent} · your {account} plan',
  'subscription.keptForget': 'Forget',
  'subscription.keptForgetLabel': 'Forget your {account} sign-in for {agent}',
  'subscription.keptForgetFailed': 'The sign-in could not be forgotten. Try again.',
  'subscription.keptNone': 'No sign-ins are kept for your tasks now.',
} as const;
