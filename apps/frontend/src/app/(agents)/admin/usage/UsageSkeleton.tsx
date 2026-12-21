/** Usage while it loads: one placeholder per headline figure, the chart and the two rankings. */
export function UsageSkeleton({ headline }: { headline: readonly { metric: string }[] }) {
  return (
    <div role="status" lang="en" className="mt-8">
      <span className="sr-only">Loading usage…</span>
      <div aria-hidden className="animate-pulse">
        <div className="grid grid-cols-2 gap-x-8 gap-y-6 sm:grid-cols-3 lg:grid-cols-5">
          {headline.map((item) => (
            <div key={item.metric} className="h-16 rounded-md bg-gray-100 dark:bg-white/5" />
          ))}
        </div>
        <div className="mt-10 h-56 rounded-md bg-gray-100 dark:bg-white/5" />
        <div className="mt-12 grid grid-cols-[repeat(auto-fit,minmax(min(100%,28rem),1fr))] gap-x-12 gap-y-10">
          <div className="h-48 rounded-md bg-gray-100 dark:bg-white/5" />
          <div className="h-48 rounded-md bg-gray-100 dark:bg-white/5" />
        </div>
      </div>
    </div>
  );
}
