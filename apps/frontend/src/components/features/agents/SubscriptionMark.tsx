import { useId } from 'react';

/** Small, local marks. The adjacent label always names the provider. */
export function SubscriptionMark({ runtime }: { runtime: string }) {
  const id = useId();
  return (
    <svg
      aria-hidden="true"
      className="h-4 w-4 shrink-0"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.8}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {mark(runtime, id)}
    </svg>
  );
}

function mark(runtime: string, id: string) {
  if (runtime === 'codex') {
    return [0, 60, 120, 180, 240, 300].map((angle) => (
      <path
        key={angle}
        transform={`rotate(${angle} 12 12)`}
        d="M7.1 11.1V6.8a5.4 5.4 0 0 1 9.8-2.9L18 5.6M7.1 11.1l8.4-4.9"
      />
    ));
  }
  if (runtime === 'claude-code') {
    return (
      <path
        className="text-orange-600 dark:text-orange-400"
        strokeWidth={2.2}
        d="M3 6l18 12M2 13l20-2M5 20L19 4M10 22l4-20M15 22L9 2M20 20L4 4M2 17l20-10"
      />
    );
  }
  if (runtime === 'antigravity') {
    return (
      <>
        <defs>
          <linearGradient id={id} x2="0" y2="1">
            <stop stopColor="#efac36" />
            <stop offset=".42" stopColor="#35b698" />
            <stop offset=".72" stopColor="#508be7" />
            <stop offset="1" stopColor="#9661df" />
          </linearGradient>
        </defs>
        <path stroke={`url(#${id})`} strokeWidth={4.2} d="M3 20C8 19 8 4 12 4S16 19 21 20" />
      </>
    );
  }
  if (runtime === 'muse') {
    return (
      <path
        className="text-blue-600 dark:text-blue-400"
        strokeWidth={2.8}
        d="M2 16C2 7 6 4 9 8L16 17C20 21 23 17 21 12C19 4 15 4 12 10L8 17Q2 22 2 16Z"
      />
    );
  }
  if (runtime === 'grok') {
    return (
      <>
        <path fill="currentColor" stroke="none" d="M2 22L21 1l-7 13zM9 11L21 1l-3 6-6 5z" />
        <path d="M5.2 16.5A8.5 8.5 0 0 1 16 4.2m3.4 3.4A8.5 8.5 0 0 1 8 19.7" />
      </>
    );
  }
  return (
    <>
      <circle cx="12" cy="12" r="9" />
      <circle cx="12" cy="9" r="3" />
      <path d="M6 18c1-5 11-5 12 0" />
    </>
  );
}
