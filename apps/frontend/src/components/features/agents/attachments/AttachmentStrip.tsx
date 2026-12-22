'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { formatBytes } from '@/lib/attachmentLimits';
import { useT } from '@/components/providers';
import { useAddedFade } from '../conversation/useArrivals';
import type { Translator } from '@/lib/i18n/translate';
import type { AttachmentEntry } from './useAttachments';
import { useCollapseHeight } from './useCollapseHeight';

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
    // A rejected file is always its own chip, so the reason stays beside the file that caused it.
    if (slash < 0 || entry.status === 'rejected') {
      groups.push({
        key: entry.key,
        label: entry.path,
        bytes: entry.size,
        members: [entry],
        folder: false,
      });
      continue;
    }
    const name = `${entry.path.slice(0, slash)}/`;
    const existing = byFolder.get(name);
    if (existing) {
      existing.members.push(entry);
      existing.bytes += entry.size;
      continue;
    }
    const group: Group = {
      key: `dir:${name}`,
      label: name,
      bytes: entry.size,
      members: [entry],
      folder: true,
    };
    byFolder.set(name, group);
    groups.push(group);
  }
  return groups;
}

/** Whether to draw the group as a picture. A rejected image is a chip, which says why. */
function previewable(group: Group): boolean {
  const entry = group.members[0]!;
  return !group.folder && entry.status !== 'rejected' && Boolean(entry.previewUrl);
}

function StrokeIcon({ d }: { d: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      aria-hidden="true"
      className="h-3.5 w-3.5 shrink-0"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d={d} />
    </svg>
  );
}

export function FolderIcon() {
  return (
    <StrokeIcon d="M3 7a2 2 0 0 1 2-2h3.6l2 2H19a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Z" />
  );
}

export function FileIcon() {
  return (
    <StrokeIcon d="M14 3v5h5M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5Z" />
  );
}

function RemoveIcon({ className }: { className: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      aria-hidden="true"
      className={className}
    >
      <path strokeLinecap="round" d="M6 6l12 12M18 6L6 18" />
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
  const rejected = entry.status === 'rejected' && !group.folder;
  const uploading = group.members.some((member) => member.status === 'uploading');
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
        {group.folder ? <FolderIcon /> : <FileIcon />}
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
          ? entry.error
          : group.folder
            ? fileCountText(t, group.members.length)
            : uploading
              ? t('attach.uploading')
              : formatBytes(group.bytes)}
      </span>
      <button
        type="button"
        disabled={disabled}
        aria-label={t('attach.remove', { name: group.label })}
        data-attachment-remove=""
        onClick={(event) => onRemove(group, event.currentTarget)}
        className="shrink-0 rounded text-muted hover:text-gray-700 disabled:opacity-50 dark:hover:text-gray-200"
      >
        <RemoveIcon className="h-3 w-3" />
      </button>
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
        <RemoveIcon className="h-3.5 w-3.5" />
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
  onRemove: (key: string) => void;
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
    group.members.forEach((member) => onRemove(member.key));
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
