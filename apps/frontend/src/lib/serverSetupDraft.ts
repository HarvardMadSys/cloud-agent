import { clearAdminDrafts } from './adminDrafts';
import { tabDraft } from './tabDraft';

// What an administrator typed to prepare servers, by account, kept in this tab until the run it was
// sent with ends. The control plane keeps a run that reached it. This is for one that did not.
const { read, keep, clear } = tabDraft('server-setup');

export { clear as clearSetupDraft, keep as keepSetupDraft };

/** What was kept, as it was written, or null. */
export function readSetupDraft(accountId: string | undefined): unknown {
  // Only what was kept without an account goes with this.
  clearAdminDrafts(undefined);
  return read(accountId);
}
