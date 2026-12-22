export function RowsSkeleton({ rows }: { rows: number }) {
  return (
    <div className="space-y-2 py-2" aria-hidden>
      {Array.from({ length: rows }, (_, index) => (
        <div key={index} className="h-7 animate-pulse rounded-lg bg-surface-muted" />
      ))}
    </div>
  );
}
