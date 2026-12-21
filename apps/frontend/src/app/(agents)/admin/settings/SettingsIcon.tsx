export function SettingsIcon({
  kind,
  className = 'h-4 w-4',
}: {
  kind: 'lock' | 'link' | 'settings' | 'review';
  className?: string;
}) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
    >
      {kind === 'lock' ? (
        <>
          <rect x="5" y="10" width="14" height="11" rx="2.5" />
          <path d="M8 10V7a4 4 0 0 1 8 0v3m-4 5v2" />
        </>
      ) : kind === 'link' ? (
        <>
          <path
            d="m10 13 4-4m-5 7-1 1a4.25 4.25 0 0 1-6-6l4-4a4.25 4.25 0 0 1 6 0m0 10a4.25 4.25 0 0 0 6 0l4-4a4.25 4.25 0 0 0-6-6l-1 1"
            transform="translate(1 0) scale(.92)"
          />
        </>
      ) : kind === 'review' ? (
        <>
          <path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9l-6-6Z" />
          <path d="M14 3v6h6m-12 6 2.5 2.5L16 12" />
        </>
      ) : (
        <>
          <path d="M4 7h6m4 0h6M4 17h10m4 0h2" />
          <circle cx="12" cy="7" r="2" />
          <circle cx="16" cy="17" r="2" />
        </>
      )}
    </svg>
  );
}
