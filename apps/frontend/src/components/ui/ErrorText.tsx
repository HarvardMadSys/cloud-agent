import type { HTMLAttributes, ReactNode } from 'react';

/**
 * The mark before an error: an exclamation point in a circle, in the text's
 * colour and at the text's size. Assistive technology skips it, since the
 * message itself says what failed.
 */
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

/**
 * An error message: the error colour, with the error mark before its first
 * line, so colour is not the only sign that something failed. The mark sits in
 * the line, so the caller's alignment and truncation still apply. The caller
 * gives the role: an alert is announced, and not every error should be.
 */
export function ErrorText({ as: Tag = 'p', className = '', children, ...props }: ErrorTextProps) {
  return (
    <Tag {...props} className={`text-status-error ${className}`}>
      <ErrorIcon className="mr-1 align-[-0.15em]" />
      {children}
    </Tag>
  );
}

/**
 * A line that says how something went, or that it failed. It stays one
 * element either way, so a live region already in the page is the one that
 * speaks: an error is an alert in the error colour with its mark, anything
 * else a status in the caller's quiet ink.
 */
export function StatusLine({
  error,
  className = '',
  quietClassName = 'text-muted',
  children,
}: {
  error: boolean;
  className?: string;
  quietClassName?: string;
  children: ReactNode;
}) {
  return (
    <p
      role={error ? 'alert' : 'status'}
      className={`${className} ${error ? 'text-status-error' : quietClassName}`}
    >
      {error ? <ErrorIcon className="mr-1 align-[-0.15em]" /> : null}
      {children}
    </p>
  );
}
