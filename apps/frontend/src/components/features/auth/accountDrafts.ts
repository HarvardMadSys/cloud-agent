import { clearComposerDrafts } from '@/components/features/agents/composer/useComposerDraft';
import { clearReturnDraft } from '@/components/features/agents/githubReturn';
import { clearSideChatDrafts } from '@/components/features/agents/conversation/sideChatStorage';
import { clearAnnouncementDraft } from '@/lib/announcementDraft';

/** Forget what an account typed and never sent, once it has left this browser. */
export function clearAccountDrafts(userId?: string): void {
  clearAnnouncementDraft(userId);
  clearSideChatDrafts(userId);
  clearComposerDrafts(userId);
  clearReturnDraft(userId);
}
