// Signing in at the deployment's model provider for a key of the owner's own:
// the button on the Models page and in the composer, and the callback page.

export const modelSignInEn = {
  'modelSignIn.action': 'Create or link a {name} account',
  'modelSignIn.leaving': 'Opening {name}…',
  'modelSignIn.description':
    'Sign up at {name}, or sign in to the account you have there, and approve a key for this account. It comes back as a connection of your own, already verified. {name} manages its billing and usage limits.',
  'modelSignIn.noticeDescription':
    'Create a {name} account, or link the one you have, to get a key of your own in one step. You can also add the Base URL, API key and model ID from another provider.',
  'modelSignIn.manual': 'Add a connection by hand',
  'modelSignIn.setUp': 'Set up models',
  'modelSignIn.settingUp': 'Setting up your models…',
  'modelSignIn.setUpDescription':
    'Get models to run your agents with, in one click. They are added to your connections, already verified.',
  'modelSignIn.setUpNoticeDescription':
    'Set up models in one click to run tasks. You can also add the Base URL, API key and model ID from another provider.',
  'modelSignIn.setUpFailed': 'Could not set up models. Try again.',
  'modelSignIn.startFailed': 'Could not start signing in. Try again.',
  'modelSignIn.finishing': 'Saving your new model connection…',
  'modelSignIn.failedTitle': 'Could not connect your model provider',
  'modelSignIn.missingCode':
    'The provider did not return a code. Nothing was saved; start again from the Models page.',
  'modelSignIn.missingState':
    'The provider did not return the sign-in state. Nothing was saved; start again from the Models page.',
  'modelSignIn.denied': 'No key was approved at the provider, so nothing was saved.',
  'modelSignIn.finishFailed':
    'The connection could not be saved. Start again from the Models page.',
  // Why the service would not sign in, by its codes (`SIGN_IN_REFUSALS` in
  // `lib/api/modelConnections.ts`): in English, as the service says it.
  'modelSignIn.refused.expired':
    'This sign-in expired or was already used. Start again from the Models page.',
  'modelSignIn.refused.inProgress':
    'Your models are already being set up. Refresh the page in a minute.',
  'modelSignIn.refused.rateLimited':
    'You started signing in too many times in the last hour. Try again later, or add the connection by hand.',
  'modelSignIn.refused.disabled': 'This deployment has not turned on model connections.',
  'modelSignIn.back': 'Back to Models',
  'modelSignIn.savedTitle': '{name} is connected',
  'modelSignIn.skipped':
    'Left off: {models}. Each is already on another of your connections, or no agent can use it with this key.',
  'modelSignIn.continue': 'Continue',
} as const;
