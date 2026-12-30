import { sessionGateEn } from './sessionGate';
import { commonEn } from './common';
import { siteFooterEn } from './siteFooter';
import { notFoundEn } from './notFound';
import { pageTitlesEn } from './pageTitles';
import { appShellEn } from './appShell';
import { avatarEn } from './avatar';
import { modelSelectionEn } from './modelSelection';
import { composerCommandsEn } from './composerCommands';
import { settingsNavigationEn } from './settingsNavigation';

/** The strings that ship with every page: signing in, errors, the footer. */
export const shellEn = {
  ...sessionGateEn,
  ...commonEn,
  ...siteFooterEn,
  ...notFoundEn,
  ...pageTitlesEn,
  ...appShellEn,
  ...avatarEn,
  ...modelSelectionEn,
  ...composerCommandsEn,
  ...settingsNavigationEn,
} as const;
