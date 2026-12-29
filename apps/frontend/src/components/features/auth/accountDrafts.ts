import { clearComposerDrafts } from '@/components/features/agents/composer/useComposerDraft';
import { clearReturnDraft } from '@/components/features/agents/githubReturn';
import { clearSideChatDrafts } from '@/components/features/agents/conversation/sideChatStorage';
import { clearAnnouncementDraft } from '@/lib/announcementDraft';
import { serverDrafts } from '@/lib/serverDrafts';
import { clearSetupDraft } from '@/lib/serverSetupDraft';

/**
 * The part of `clearAccountDrafts` that each tab holds for itself, for the tabs that hear of a
 * sign-out. The rest is the browser's: a tab that hears late would delete what the account has
 * typed since it signed in again.
 */
export function clearTabDrafts(userId?: string): void {
  clearAnnouncementDraft(userId);
  clearSideChatDrafts(userId);
  clearReturnDraft(userId);
  serverDrafts.delete(userId);
  clearSetupDraft(userId);
}

/** Forget what an account typed and never sent, once it has left this browser. */
export function clearAccountDrafts(userId?: string): void {
  clearTabDrafts(userId);
  clearComposerDrafts(userId);
}
