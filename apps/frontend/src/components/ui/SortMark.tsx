/** Which way a column is sorted, or, without a direction, that it can be. */
export function SortMark({ direction }: { direction?: 'asc' | 'desc' }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="4 1 8 14"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.6}
      strokeLinecap="round"
      strokeLinejoin="round"
      className="h-3.5 w-2 shrink-0"
    >
      {direction !== 'desc' && <path d={direction ? 'M8 12.5v-9M5 6.5l3-3 3 3' : 'm5 6 3-3 3 3'} />}
      {direction !== 'asc' && <path d={direction ? 'M8 3.5v9M5 9.5l3 3 3-3' : 'm5 10 3 3 3-3'} />}
    </svg>
  );
}
