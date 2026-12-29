import {
  McpSubmenu,
  ModelChoices,
  PickerList,
  SshSubmenu,
} from '@/components/features/agents/composer/popupParts';

/** For a test that opens a composer's popup, which it does before the page is idle. */
export async function loadPopupParts(): Promise<void> {
  const parts = [PickerList, McpSubmenu, SshSubmenu, ModelChoices];
  await Promise.all(parts.map((part) => part.load()));
}
