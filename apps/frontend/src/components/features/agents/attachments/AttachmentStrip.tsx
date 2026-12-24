'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { formatFileSize } from '@/lib/metricFormat';
import { useT } from '@/components/providers';
import { useAddedFade } from '../conversation/useArrivals';
import type { Translator } from '@/lib/i18n/translate';
import { CloseIcon, FolderIcon } from '@/components/ui/icons';
import type { AttachmentEntry } from './useAttachments';
import { useCollapseHeight } from './useCollapseHeight';
import { IconButton } from '@/components/ui/IconButton';

export function fileCountText(t: Translator, count: number): string {
  return count === 1 ? t('attach.fileCountOne') : t('attach.fileCount', { count });
}

/** A folder upload arrives as one entry per file; the strip shows the folder. */
interface Group {
  key: string;
  label: string;
  bytes: number;
  members: AttachmentEntry[];
  folder: boolean;
}

export function groupAttachments(entries: AttachmentEntry[]): Group[] {
  const groups: Group[] = [];
  const byFolder = new Map<string, Group>();
  for (const entry of entries) {
    const slash = entry.path.indexOf('/');
    const rejected = entry.status === 'rejected';
    const name = `${entry.path.slice(0, slash)}/`;
    // A rejected file keeps out of its folder's chip, so that its reason is in view. A folder can
    // hold thousands of them: those rejected for one reason share a chip.
    const shared = rejected ? `${name}\n${entry.error}` : name;
    const existing = slash < 0 ? undefined : byFolder.get(shared);
    if (existing) {
      existing.members.push(entry);
      existing.bytes += entry.size;
      existing.label = name;
      existing.folder = true;
      continue;
    }
    const folder = slash >= 0 && !rejected;
    const group: Group = {
      key: folder ? `dir:${name}` : entry.key,
      label: folder ? name : entry.path,
      bytes: entry.size,
      members: [entry],
      folder,
    };
    if (slash >= 0) byFolder.set(shared, group);
    groups.push(group);
  }
  return groups;
}

/** Whether to draw the group as a picture. A rejected image is a chip, which says why. */
function previewable(group: Group): boolean {
  const entry = group.members[0]!;
  return !group.folder && entry.status !== 'rejected' && Boolean(entry.previewUrl);
}

export function FileIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0"
    >
      <path d="M14 3v5h5M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z" />
    </svg>
  );
}

/** Remove every file a strip item stands for; the button is where focus was. */
type Remove = (group: Group, button: HTMLButtonElement) => void;

function FileChip({
  group,
  onRemove,
  disabled,
}: {
  group: Group;
  onRemove: Remove;
  disabled: boolean;
}) {
  const t = useT();
  const entry = group.members[0]!;
  const rejected = entry.status === 'rejected';
  const uploading = group.members.some((member) => member.status === 'uploading');
  const count = group.members.length;
  return (
    <li
      data-attachment-key={group.key}
      className={`inline-flex max-w-full items-center gap-1.5 rounded-md border px-2 py-1 ${
        rejected
          ? 'border-amber-300 bg-amber-50 dark:border-amber-500/40 dark:bg-amber-500/10'
          : 'border-gray-200 bg-gray-50 dark:border-white/10 dark:bg-white/5'
      }`}
    >
      <span className={rejected ? 'text-amber-700 dark:text-amber-400' : 'text-muted'}>
        {group.folder ? <FolderIcon size={14} /> : <FileIcon />}
      </span>
      <span
        title={group.label}
        className={`truncate font-mono text-[12px] ${
          rejected ? 'text-amber-800 dark:text-amber-300' : 'text-gray-700 dark:text-gray-200'
        }`}
      >
        {group.label}
      </span>
      <span
        className={`shrink-0 text-[12px] ${
          rejected ? 'text-amber-700 dark:text-amber-400' : 'text-secondary'
        }`}
      >
        {rejected
          ? `${group.folder ? `${fileCountText(t, count)} · ` : ''}${entry.error}`
          : group.folder
            ? fileCountText(t, count)
            : uploading
              ? t('attach.uploading')
              : formatFileSize(group.bytes)}
      </span>
      <IconButton
        disabled={disabled}
        label={t('attach.remove', { name: group.label })}
        data-attachment-remove=""
        onClick={(event) => onRemove(group, event.currentTarget)}
        size="row"
        className="-mr-2"
      >
        <CloseIcon size={12} />
      </IconButton>
    </li>
  );
}

/**
 * One picture. Bytes that do not decode are reported through `onBroken`: the entry still sends, but
 * the strip draws it as a chip.
 */
function ImageThumb({
  group,
  onRemove,
  onBroken,
  disabled,
}: {
  group: Group;
  onRemove: Remove;
  onBroken: (key: string) => void;
  disabled: boolean;
}) {
  const t = useT();
  const entry = group.members[0]!;
  const uploading = entry.status === 'uploading';
  return (
    <li
      data-attachment-key={group.key}
      className="relative h-28 w-28 shrink-0 overflow-hidden rounded-xl border border-border bg-surface-muted sm:h-32 sm:w-32"
    >
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img
        src={entry.previewUrl}
        alt={entry.path}
        title={entry.path}
        decoding="async"
        draggable={false}
        onError={() => onBroken(group.key)}
        // A screenshot's heading is at its top; keep that in view when cropping.
        className={`h-full w-full object-cover object-top transition-opacity ${
          uploading ? 'opacity-60' : 'opacity-100'
        }`}
      />
      {uploading ? (
        <span className="pointer-events-none absolute inset-x-0 bottom-0 bg-surface/85 px-1.5 py-1 text-center text-[12px] leading-4 text-secondary">
          {t('attach.uploading')}
        </span>
      ) : null}
      <button
        type="button"
        disabled={disabled}
        aria-label={t('attach.remove', { name: entry.path })}
        data-attachment-remove=""
        onClick={(event) => onRemove(group, event.currentTarget)}
        className="ui-focus-ring absolute right-1.5 top-1.5 flex h-6 w-6 items-center justify-center rounded-full bg-gray-900/70 text-white shadow-sm ring-1 ring-white/40 transition-colors hover:bg-gray-900/90 disabled:opacity-50 [@media(pointer:coarse)]:h-8 [@media(pointer:coarse)]:w-8"
      >
        <CloseIcon size={14} />
      </button>
    </li>
  );
}

export function AttachmentStrip({
  entries,
  onRemove,
  disabled = false,
}: {
  entries: AttachmentEntry[];
  onRemove: (keys: string[]) => void;
  disabled?: boolean;
}) {
  // Where focus goes once the removed item's button is gone: the button now in its place, the one
  // before it, or the message box. Lost to the page, the next Escape would stop a running task.
  const pending = useRef<{ scope: HTMLElement; index: number } | null>(null);
  const [broken, setBroken] = useState<ReadonlySet<string>>(() => new Set());
  const markBroken = useCallback(
    (key: string) => setBroken((old) => (old.has(key) ? old : new Set(old).add(key))),
    [],
  );
  const groups = useMemo(() => groupAttachments(entries), [entries]);
  const shown = (group: Group) => previewable(group) && !broken.has(group.key);
  const pictures = groups.filter(shown);
  const files = groups.filter((group) => !shown(group));
  // A new value whenever the rows' height may change without a change in count, so the space starts
  // to ease in the same commit instead of a frame later.
  const drawnFrom = useMemo(() => ({ entries, broken }), [entries, broken]);
  const { frameRef, contentRef, mounted } = useCollapseHeight(groups.length, drawnFrom);
  // A file added to the message fades in as its room opens; one that was
  // there when the composer was drawn, such as a restored draft's, does not.
  const groupKeys = useMemo(() => groups.map((group) => group.key), [groups]);
  useAddedFade(contentRef, 'data-attachment-key', groupKeys);

  useEffect(() => {
    const next = pending.current;
    pending.current = null;
    if (!next) return;
    // A user who has already put focus somewhere else since the click keeps it.
    const active = document.activeElement;
    if (active && active !== document.body && active.isConnected) return;
    const buttons = next.scope.querySelectorAll<HTMLButtonElement>('[data-attachment-remove]');
    const target =
      buttons[Math.min(next.index, buttons.length - 1)] ?? next.scope.querySelector('textarea');
    target?.focus();
  }, [entries]);
  const remove: Remove = (group, button) => {
    const scope = button.closest('[data-attachment-strip]')?.parentElement;
    if (scope && document.activeElement === button) {
      const buttons = [...scope.querySelectorAll('[data-attachment-remove]')];
      pending.current = { scope, index: buttons.indexOf(button) };
    }
    onRemove(group.members.map((member) => member.key));
  };
  if (!mounted) return null;
  return (
    <div ref={frameRef} data-attachment-strip="">
      <div ref={contentRef} className="flex flex-col gap-2 px-4 pt-3">
        {pictures.length ? (
          <ul className="flex flex-wrap gap-2">
            {pictures.map((group) => (
              <ImageThumb
                key={group.key}
                group={group}
                onRemove={remove}
                onBroken={markBroken}
                disabled={disabled}
              />
            ))}
          </ul>
        ) : null}
        {files.length ? (
          <ul className="flex flex-wrap gap-1.5">
            {files.map((group) => (
              <FileChip key={group.key} group={group} onRemove={remove} disabled={disabled} />
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  );
}
