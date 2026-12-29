/**
 * The on/off control. `busy` keeps it focusable while a change is saved, and ignores presses until
 * then. A press scales the thumb alone, so nothing around it moves.
 */
export function Switch({
  checked,
  onChange,
  disabled = false,
  busy = false,
  ...named
}: {
  checked: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
  busy?: boolean;
  id?: string;
  /** For a name the row beside it may cut short. */
  title?: string;
  'aria-label'?: string;
  'aria-labelledby'?: string;
  'aria-describedby'?: string;
}) {
  return (
    <button
      {...named}
      type="button"
      role="switch"
      aria-checked={checked}
      aria-disabled={busy || undefined}
      disabled={disabled}
      onClick={() => {
        if (!busy) onChange(!checked);
      }}
      className="ui-focus-ring group/switch relative inline-flex h-8 w-9 shrink-0 items-center rounded-full disabled:cursor-not-allowed disabled:opacity-50 aria-disabled:cursor-not-allowed aria-disabled:opacity-50 [@media(pointer:coarse)]:h-11 [@media(pointer:coarse)]:w-11 [@media(pointer:coarse)]:justify-center"
    >
      <span
        aria-hidden="true"
        className={`flex h-5 w-9 items-center rounded-full p-0.5 transition-colors motion-reduce:transition-none ${checked ? 'bg-foreground' : 'bg-border-strong'}`}
      >
        <span
          className={`h-4 w-4 rounded-full bg-surface shadow-xs transition-transform duration-snappy ease-spring-snappy motion-reduce:transition-none group-[:active:not(:disabled):not([aria-disabled=true])]/switch:scale-90 ${checked ? 'translate-x-4' : ''}`}
        />
      </span>
    </button>
  );
}
