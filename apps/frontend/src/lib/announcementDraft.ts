import { tabDraft } from './tabDraft';

// An announcement written and not sent, kept in this tab while its administrator looks elsewhere.
// It goes with a send that succeeds, and with the account's other drafts as it signs out.
export const {
  read: readAnnouncementDraft,
  keep: keepAnnouncementDraft,
  clear: clearAnnouncementDraft,
} = tabDraft('announcement');
