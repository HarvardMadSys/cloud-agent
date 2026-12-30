import { english } from '../english';

export const modelSignInEn = english({
  'modelSignIn.action': 'Create or link an account at {name}',
  'modelSignIn.leaving': 'Opening {name}…',
  'modelSignIn.description':
    'You approve a key at {name}, and it comes back as a verified connection of your own. {name} bills it and sets its usage limits.',
  'modelSignIn.noticeDescription':
    'Create an account at {name}, or link the one you have, to get a key of your own in one step.',
  'modelSignIn.manual': 'Add a connection by hand',
  'modelSignIn.setUp': 'Set up models',
  'modelSignIn.settingUp': 'Setting up your models…',
  'modelSignIn.setUpTitle': 'Add verified models to your connections',
  'modelSignIn.setUpNoticeDescription': 'Set up models in one click to run tasks.',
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
});
