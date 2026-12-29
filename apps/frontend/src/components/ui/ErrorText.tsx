import type { HTMLAttributes, ReactNode } from 'react';

export function ErrorIcon({ className = '' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      data-error-icon=""
      viewBox="0 0 16 16"
      fill="none"
      className={`inline-block h-[1em] w-[1em] shrink-0 ${className}`}
    >
      <circle cx="8" cy="8" r="6.25" stroke="currentColor" strokeWidth={1.5} />
      <path d="M8 4.75v3.5" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" />
      <circle cx="8" cy="10.9" r="0.95" fill="currentColor" />
    </svg>
  );
}

type ErrorTextProps = HTMLAttributes<HTMLElement> & {
  as?: 'p' | 'span' | 'div';
  children: ReactNode;
};

/** An error message with a mark, so colour is not its only sign. The caller gives the role. */
export function ErrorText({ as: Tag = 'p', className = '', children, ...props }: ErrorTextProps) {
  return (
    <Tag {...props} className={`text-status-error ${className}`}>
      <ErrorIcon className="mr-1 align-[-0.15em]" />
      {children}
    </Tag>
  );
}

/** One element for both outcomes, so a live region already in the page is the one that speaks. */
export function StatusLine({
  id,
  error,
  className = '',
  quietClassName = 'text-muted',
  children,
}: {
  id?: string;
  error: boolean;
  className?: string;
  quietClassName?: string;
  children: ReactNode;
}) {
  return (
    <p
      id={id}
      role={error ? 'alert' : 'status'}
      className={`${className} ${error ? 'text-status-error' : quietClassName}`}
    >
      {error ? <ErrorIcon className="mr-1 align-[-0.15em]" /> : null}
      {children}
    </p>
  );
}
