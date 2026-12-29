import { Spinner } from '@/components/ui/Spinner';

/** The arrow of what sends a message or starts a task: all New task needs of the composer. */
export function SendMark({ busy }: { busy: boolean }) {
  return busy ? (
    <Spinner />
  ) : (
    <svg
      aria-hidden="true"
      className="h-4 w-4"
      fill="none"
      viewBox="0 0 24 24"
      stroke="currentColor"
      strokeWidth={2}
    >
      <path strokeLinecap="round" strokeLinejoin="round" d="M12 19V5m0 0-6 6m6-6 6 6" />
    </svg>
  );
}
