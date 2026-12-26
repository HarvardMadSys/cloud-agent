import { english } from '../english';

export const termsReaderEn = english({
  'terms.eyebrow': 'Legal',
  'terms.loadFailed': 'The Terms of Service could not be loaded.',
  'terms.shownIn': 'Not published in your language. Shown in {language}.',
  'terms.textLabel': 'Terms of Service text',
  'terms.externalIntro': 'This deployment publishes its Terms of Service on another site.',
  'terms.externalOpen': 'Open the Terms of Service',
  'terms.externalNote': 'It opens in a new tab. Agree only once you have read it.',
  'terms.alsoPublished': 'Also published on another site',
  'terms.noneConsent': 'Creating an account still requires agreeing to them.',
  'terms.scrollHint': 'Read to the end of the Terms to agree.',
  'terms.reachedEnd': 'You have reached the end of the Terms.',
  'terms.confirmTitle': 'Confirm each statement',
  'terms.confirmHint': 'Confirm each statement to agree.',
  'terms.agreeButton': 'Agree',
  'terms.disagreeButton': 'Disagree',
  'terms.close': 'Close',
  'terms.statusPending':
    'Read the Terms of Service and agree to them before you create your account.',
  'terms.statusAgreed': 'You agreed to the Terms of Service.',
  'terms.statusDeclined': 'You did not agree. An account cannot be created without agreeing.',
  'terms.statusChanged':
    'The Terms of Service changed after you agreed. Read them again to continue.',
  'terms.read': 'Read and agree',
  'terms.readAgain': 'Read again',
  'signup.termsRequired': 'Agree to the Terms of Service before you create your account.',
  'signup.captchaRequired': 'Complete the check before you create your account.',
  'signup.codeRequired': 'Enter the six-digit code sent to your phone.',
  'signup.optionsFailed': 'Sign-up could not be loaded.',
} as const);
