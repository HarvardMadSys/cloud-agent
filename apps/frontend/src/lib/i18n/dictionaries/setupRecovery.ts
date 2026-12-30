import { english } from '../english';

/** `/setup`, which the deployment's recovery token opens. Its settings are Admin's, in English. */
export const setupRecoveryEn = english({
  'setupRecovery.title': 'Administrator setup',
  'setupRecovery.description': 'Use the recovery token supplied when this service was deployed.',
  'setupRecovery.token': 'Administrator recovery token',
  'setupRecovery.tokenAbout':
    'The token is kept only while this page is open. Reloading or locking setup clears it.',
  'setupRecovery.unlock': 'Unlock setup',
  'setupRecovery.lock': 'Lock setup',
  'setupRecovery.signIn': 'Go to sign-in',
  'setupRecovery.denied': 'The recovery token was not accepted.',
} as const);
