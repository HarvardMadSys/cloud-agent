import { singleKeyLabel } from '@/lib/keyboardShortcuts';

/**
 * The keys of a shortcut as caps: `f e` is two, pressed one after the other,
 * and `O` is Shift and O, pressed together.
 */
export function KeyCaps({ keys }: { keys: string }) {
  return (
    <span className="flex shrink-0 gap-1">
      {singleKeyLabel(keys)
        .split(/ \+ | /)
        .map((key, index) => (
          <kbd
            key={`${key}-${index}`}
            className="rounded border border-border bg-surface-muted px-1.5 py-0.5 font-mono text-xs text-foreground"
          >
            {key}
          </kbd>
        ))}
    </span>
  );
}
