import { accountAdminEn } from './accountAdmin';
import { accountParityEn } from './accountParity';
import { providerSignInEn } from './providerSignIn';
import { sessionGateEn } from './sessionGate';
import { termsReaderEn } from './termsReader';

export const accountsEn = {
  ...accountParityEn,
  ...termsReaderEn,
  ...accountAdminEn,
  ...providerSignInEn,
  ...sessionGateEn,
  'common.loading': 'Loading…',
  'common.retry': 'Retry',
  // Read after the name of a link that opens in a new tab, which its arrow shows.
  'common.opensInNewTab': '(opens in a new tab)',
  'common.refreshFailed': 'Refresh failed — showing the last successful read.',
  // A failure that came with no words of its own, where nothing more is known.
  'common.failed': 'Something went wrong. Try again.',
  // A request that got no answer at all: the reader can check their connection.
  'common.networkError': 'Network error. Please check your connection.',
  // What a response that is not JSON says, by its status (`ERROR_MESSAGES`),
  // and a failure with no words at all where a page has none of its own.
  'common.tooManyRequests': 'Too many requests. Please try again later',
  'common.timedOut': 'Request timeout. Please try again',
  'common.unavailable': 'Service temporarily unavailable. Please try again shortly',
  'common.serverError': 'Server error. Please try again in a moment',
  'common.unknownError': 'An unknown error occurred. Please try again',

  'account.login': 'Sign in',
  'signup.stepAccount': 'Account',
  'signup.stepVerify': 'Verify email',
  'signup.stepAccess': 'Get access',
  'account.loginDescription': 'Continue to your workspace.',
  'account.signup': 'Create account',
  'account.email': 'Email',
  'account.password': 'Password',
  'account.confirmPassword': 'Confirm password',
  'account.passwordRules':
    'Use 8–1024 characters, including uppercase and lowercase letters and a number.',
  'account.passwordMismatch': 'Passwords do not match.',
  'account.ruleLength': '8+ characters',
  'account.ruleUpper': 'Uppercase',
  'account.ruleLower': 'Lowercase',
  'account.ruleNumber': 'Number',
  'account.showPassword': 'Show password',
  'account.backLogin': 'Back to sign in',
  'account.signingIn': 'Signing in…',
  'account.saving': 'Submitting…',
  'account.resend': 'Resend verification email',
  'account.forgot': 'Forgot password?',
  'account.sendLink': 'Send email',
  'account.checkEmail': 'Check your email',
  'account.signupSent':
    'If this email can be registered, a verification link is on its way. After verifying, sign in to submit your application. If you already have an account, sign in or reset your password.',
  'account.signupSentCode':
    'If this email can be registered, a verification email with a link and a 6-digit code is on its way. Enter the code below, or open the link. After verifying, sign in to submit your application. If you already have an account, sign in or reset your password.',
  'account.mailSent':
    'If this account is eligible, an email is on its way. Check your inbox and spam folder.',
  'account.mailUnavailable':
    'This deployment cannot send email, so it cannot send this link. Ask the service administrator for help.',
  'account.resetPassword': 'Reset password',
  'account.verifyEmail': 'Verify email',
  'account.verifyDescription': 'Confirm this email address to finish creating your account.',
  'account.verifyDone': 'Email verified. Sign in to apply for Cloud Agent access.',
  'account.verifyNeedsPassword':
    'Enter the password you chose for this account, or open the link in the email in the browser you signed up or signed in with. Forgot the password? Reset it by email: the reset link works in any browser and verifies this address too.',
  'account.resetDone':
    'Password updated. Previous sessions have been signed out. Sign in with your new password.',
  'account.missingToken': 'This link is incomplete. Request a new email and open its link.',
  'account.missingTokenCode':
    'This link is incomplete. Enter the code from the email instead, or request a new email.',
  'account.emailCode': 'Code from the email',
  'account.emailCodeHint':
    'Enter the 6-digit code from the verification email here, or open its link.',
  'account.emailCodeNeedsPassword':
    'Enter the password you chose for this account with the code, or enter the code in the browser you signed up or signed in with. Forgot the password? Reset it by email: the reset link works in any browser and verifies this address too.',
  'account.emailCodeInvalid':
    'That code is not valid. Enter the code from the latest verification email, or open its link. After five wrong tries, request a new email.',
  'account.emailCodeLinkOnly':
    'A code cannot verify this address. Open the link in the latest verification email, or request a new email and open its link.',
  'account.newLink': 'Request a new link',
  'account.unavailable': 'Account registration unavailable',
  'account.registrationClosed':
    'This deployment does not currently offer local account registration.',
  'account.signout': 'Sign out',
  'waitlist.title': 'Cloud Agent access',
  'waitlist.description': 'Your account is ready. Agent access is reviewed separately.',
  'waitlist.status.not_applied': 'Apply for access',
  'waitlist.status.pending': 'Waiting for review',
  'waitlist.status.approved': 'Access approved',
  'waitlist.status.rejected': 'Application declined',
  'waitlist.status.revoked': 'Access withdrawn',
  'waitlist.body.not_applied':
    'Tell us how you plan to use Cloud Agent. An administrator will review your application.',
  'waitlist.body.pending':
    'Your application has been received. You can sign in here to check its status.',
  'waitlist.body.approved':
    'You can now use Cloud Agent. Configure your model connection to begin.',
  'waitlist.body.rejected': 'You can update your use case and submit a new application.',
  'waitlist.body.revoked':
    'New Agent work is blocked. You can submit a new application for review.',
  'waitlist.purpose': 'How will you use Cloud Agent?',
  'waitlist.purposeHint': 'Optional · up to 2,000 characters. Do not include secrets.',
  'waitlist.apply': 'Submit application',
  'waitlist.reapply': 'Submit a new application',
  'waitlist.refresh': 'Refresh status',
  'waitlist.openAgent': 'Open Cloud Agent',
  'waitlist.loadFailed': 'Could not load your application. Try refreshing its status.',
} as const;
