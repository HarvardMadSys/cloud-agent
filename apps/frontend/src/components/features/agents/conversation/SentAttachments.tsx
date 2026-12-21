'use client';

// The files a sent prompt carried, as chips over its bubble: each file's name
// and size, a folder upload as one chip with its file count. The agent reads
// them under the sandbox's `/uploads`, which the workspace browser does not
// list, so a chip names that path on hover and opens nothing.

import { useT } from '@/components/providers';
import { formatBytes } from '@/lib/attachmentLimits';
import { FileIcon, FolderIcon } from '../attachments/AttachmentStrip';
import type { AgentThreadMessage, AttachedFile } from '../types';
import type { ConversationTurnDescription } from './conversationTurnNavigation';

interface SentChip {
  key: string;
  label: string;
  /** The path under `/uploads`: the file's, or the folder's with a trailing slash. */
  path: string;
  bytes: number;
  files: number;
  folder: boolean;
}

/** One chip per plain file and one per uploaded folder, in the order they were sent. */
export function sentChips(files: AttachedFile[]): SentChip[] {
  const chips: SentChip[] = [];
  const folders = new Map<string, SentChip>();
  for (const file of files) {
    const slash = file.path.indexOf('/');
    if (slash < 0) {
      chips.push({
        key: file.path,
        label: file.path,
        path: file.path,
        bytes: file.sizeBytes,
        files: 1,
        folder: false,
      });
      continue;
    }
    const name = `${file.path.slice(0, slash)}/`;
    const known = folders.get(name);
    if (known) {
      known.bytes += file.sizeBytes;
      known.files += 1;
      continue;
    }
    const chip = {
      key: `dir:${name}`,
      label: name,
      path: name,
      bytes: file.sizeBytes,
      files: 1,
      folder: true,
    };
    folders.set(name, chip);
    chips.push(chip);
  }
  return chips;
}

/**
 * The files `message` carried: the turn's files when it is the transcript's
 * copy of the turn's prompt, the first user message that did not arrive
 * mid-turn. A turn that shows its prompt as a separate card puts them there.
 */
export function filesSentWith(
  turn: Pick<ConversationTurnDescription, 'promptCard' | 'messages' | 'attachments'>,
  message: AgentThreadMessage,
): AttachedFile[] | undefined {
  if (!turn.attachments || turn.promptCard !== null) return undefined;
  const prompt = turn.messages.find((item) => item.role === 'user' && !item.midTurn);
  return prompt?.id === message.id ? turn.attachments : undefined;
}

export function SentAttachments({ files }: { files: AttachedFile[] }) {
  const t = useT();
  const chips = sentChips(files);
  if (chips.length === 0) return null;
  return (
    <ul aria-label={t('attach.sent')} className="mb-1 flex flex-wrap justify-end gap-1">
      {chips.map((chip) => (
        <li
          key={chip.key}
          title={t('attach.sentAt', { path: chip.path })}
          className="inline-flex max-w-full items-center gap-1.5 rounded-md border border-gray-200 bg-gray-50 px-2 py-1 dark:border-white/10 dark:bg-white/5"
        >
          <span className="text-muted">{chip.folder ? <FolderIcon /> : <FileIcon />}</span>
          <span className="truncate font-mono text-[12px] text-gray-700 dark:text-gray-200">
            {chip.label}
          </span>
          <span className="shrink-0 text-[12px] text-muted">
            {chip.folder ? t('attach.fileCount', { count: chip.files }) : formatBytes(chip.bytes)}
          </span>
        </li>
      ))}
    </ul>
  );
}
