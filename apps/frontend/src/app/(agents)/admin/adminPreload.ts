// Reads what the admin pages open with before they are opened. The admin layout loads this file
// once a page is on screen (`usePreloadedAdminPages.ts`), so the pages do not download it.

import { readAhead, type Preload } from '@/lib/query/readAhead';
import { adminRefusals } from './adminKept';
import { sessions } from './reads/activity';
import { auditLog } from './reads/audit';
import { databaseBackup, databaseTables } from './reads/database';
import { measurementWriter, profilingControl, profilingRuns, samples } from './reads/measurements';
import { overviewSummary, recentChanges, securityChecks } from './reads/overview';
import { sandboxCount, sandboxInventory } from './reads/sandboxes';
import {
  autoScaling,
  computeConnections,
  computeOperations,
  computeProviders,
  computeServers,
  runnerPool,
} from './reads/servers';
import { providedConnections } from './reads/models';
import { adminGrants, administrators, adminTokens } from './reads/security';
import { archiveSettings } from './reads/settings';
import { teams } from './reads/teams';
import { accountMail, people, signupDomains } from './reads/users';
import { selectionFromQuery as activitySelection } from './activity/filters';
import { EMPTY_SELECTION, sampleFilters } from './measurements/selection';

/**
 * In the order of the pages' tabs, with the tabs inside a page last. Only what is cheap for the
 * control plane, since nobody has opened these pages yet. Left to the page that shows them:
 * the week's usage on the Overview and Usage and a measurement run's timings, which add up many
 * records, and pgAdmin's state and the agents' updates, for which the control plane asks other
 * services.
 */
const PRELOADS: Preload[] = [
  (account) => overviewSummary.preload(account),
  (account) => securityChecks.preload(account),
  (account) => recentChanges.preload(account),
  (account) => computeServers.preload(account),
  (account) => runnerPool.preload(account),
  (account) => people.preload(account, '', 0),
  (account) => auditLog.preload(account, ''),
  (account) => computeProviders.preload(account),
  (account) => computeConnections.preload(account),
  (account) => computeOperations.preload(account),
  (account) => autoScaling.preload(account),
  (account) => sandboxCount.preload(account, 'running', false),
  (account) => sandboxCount.preload(account, 'stopped', false),
  (account) => sandboxInventory.preload(account, 'running', false),
  (account) => {
    const { days, filters } = activitySelection('');
    return sessions.preload(account, days, filters);
  },
  async (account) => {
    const list = await profilingRuns.preload(account);
    const newest = list?.runs[0]?.run_id;
    if (newest) await samples.preload(account, sampleFilters(EMPTY_SELECTION, newest));
  },
  (account) => profilingControl.preload(account),
  (account) => measurementWriter.preload(account),
  (account) => databaseTables.preload(account),
  (account) => databaseBackup.preload(account),
  (account) => archiveSettings.preload(account),
  (account) => administrators.preload(account),
  (account) => adminGrants.preload(account),
  (account) => adminTokens.preload(account),
  (account) => providedConnections.preload(account),
  (account) => teams.preload(account, '', 'active'),
  (account) => signupDomains.preload(account),
  (account) => accountMail.preload(account, 0),
];

/**
 * Reads what the admin pages open with and is not kept yet, until it is stopped or a request is
 * refused: the rest would be too.
 */
export function preloadAdminPages(account: string): () => void {
  const refusals = adminRefusals();
  return readAhead(
    PRELOADS.map(
      (preload) => async (reader) => (adminRefusals() === refusals ? preload(reader) : undefined),
    ),
    account,
  );
}
