/** Usage while it loads: one placeholder per headline figure, the chart and the two rankings. */
export function UsageSkeleton({ headline }: { headline: readonly { metric: string }[] }) {
  return (
    <div role="status" lang="en">
      <span className="sr-only">Loading usage…</span>
      <div aria-hidden className="animate-pulse">
        <div className="grid grid-cols-2 gap-x-8 gap-y-5 sm:grid-cols-4">
          {headline.map((item) => (
            <div key={item.metric} className="h-20 rounded-md bg-surface-muted" />
          ))}
        </div>
        <div className="mt-6 h-64 rounded-md bg-surface-muted" />
        <div className="mt-8 grid grid-cols-[repeat(auto-fit,minmax(min(100%,26rem),1fr))] gap-x-8 gap-y-8">
          <div className="h-48 rounded-md bg-surface-muted" />
          <div className="h-48 rounded-md bg-surface-muted" />
        </div>
      </div>
    </div>
  );
}
