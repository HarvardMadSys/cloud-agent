'use client';

import { onDemand } from '@/lib/onDemand';
import type { SideChatTab, WorkspaceTab } from '../workspace/useWorkspaceTabs';

export interface SideChatsMenuProps {
  threadId: string;
  userId?: string;
  /** Whether the workspace is open: a list nobody sees is not read. */
  shown: boolean;
  /** The tabs that are open. */
  chats: SideChatTab[];
  onOpen: (chat: Omit<SideChatTab, 'number'>) => void;
  onClose: (id: SideChatTab['id']) => WorkspaceTab;
}

/** Most tasks have no side chat, so there is nothing to show while the code loads. */
export const SideChatsMenu = onDemand<SideChatsMenuProps>(
  () => import('./SideChatsMenu').then((module) => module.SideChatsMenu),
  () => null,
);
