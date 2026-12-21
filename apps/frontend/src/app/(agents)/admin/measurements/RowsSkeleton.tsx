export function RowsSkeleton({ rows }: { rows: number }) {
  return (
    <div className="space-y-2 px-5 py-4" aria-hidden>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="h-7 animate-pulse rounded-lg bg-gray-100 dark:bg-white/5" />
      ))}
    </div>
  );
}
