// An agent on its owner's own vendor subscription: the new-task composer's
// mode for it, how its models read in the pickers, and the sign-in that runs
// the agent's own login in the chat's sandbox (the Terminal tab of the chat's
// workspace).

export const subscriptionSignInEn = {
  'subscription.modeOffer': 'Have your own plan with an agent’s vendor?',
  'subscription.modeUse': 'Run on your own subscription',
  'subscription.modeTitle': 'Your own subscription',
  'subscription.modeDescription':
    'The agent runs on your own plan with its vendor, not on a model connection. Once the chat starts, sign in from its Terminal tab with the agent’s own login. The sign-in lasts while the chat’s sandbox runs.',
  'subscription.modeLeave': 'Use a model connection instead',
  'subscription.choice': '{model} · your {account} plan',
  'subscription.choiceUnknown': '{model} · your own subscription',
  'subscription.signIn': 'Sign in to {account}',
  'subscription.signInHint':
    'This chat runs {agent} on your own {account} plan. Sign in with {agent}’s own login, which runs here as this chat’s agent. The sign-in stays in this chat’s sandbox, and this service never receives it. It lasts while the sandbox runs: after the sandbox stops, sign in here again.',
  'subscription.signInClaude':
    'Open the link it prints, sign in to Claude, and paste the code Claude shows into the terminal.',
  'subscription.signInCodex':
    'Open the link it prints and enter the code it shows. If ChatGPT refuses, first allow device code sign-in in ChatGPT’s security settings.',
  'subscription.signInGrok':
    'Open the link it prints, sign in to Grok, and enter the code it shows.',
  'subscription.signInMuse':
    'Open the link it prints, sign in with your Meta account, and approve the code it shows.',
  'subscription.signInAntigravity':
    'Open the link it prints, sign in with your Google account, and paste the code Google shows into the terminal.',
} as const;
