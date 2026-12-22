const SIZES = {
  /** Beside words, in their ink; `className` may give it another. */
  sm: 'h-3 w-3 border-[1.5px] border-current border-t-transparent',
  /** Alone on a page that is still opening. */
  lg: 'h-8 w-8 border-2 border-border border-t-accent',
};

/** The turning ring of something under way. Say what it is in words beside it, or in `label`. */
export function Spinner({
  size = 'sm',
  label,
  className = '',
}: {
  size?: keyof typeof SIZES;
  label?: string;
  className?: string;
}) {
  return (
    <span
      {...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': true })}
      className={`block shrink-0 animate-spin rounded-full motion-reduce:animate-none ${SIZES[size]} ${className}`}
    />
  );
}
