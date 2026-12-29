import type { TranslationKey, Translator } from '@/lib/i18n/translate';
import type { SideChatTab, WorkspaceTab } from './useWorkspaceTabs';

type FixedTab = Exclude<WorkspaceTab, SideChatTab['id']>;

/** What a phone calls the workspace's parts, each of which is a page there. */
export const PART_NAMES: Record<FixedTab, TranslationKey> = {
  git: 'jobPage.changes',
  files: 'jobPage.files',
  terminal: 'jobPage.terminal',
  environment: 'environment.title',
};

export function sideChatName(chat: SideChatTab, t: Translator): string {
  const name = t(chat.reviewPrompt ? 'review.tab' : 'sideChat.tab');
  return chat.number === 1 ? name : `${name} ${chat.number}`;
}

export function partName(tab: WorkspaceTab, chats: SideChatTab[], t: Translator): string {
  const chat = chats.find(({ id }) => id === tab);
  return chat ? sideChatName(chat, t) : t(PART_NAMES[tab as FixedTab]);
}
