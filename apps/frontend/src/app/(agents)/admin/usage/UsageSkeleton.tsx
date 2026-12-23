import { Bone } from '@/components/ui/Bone';

import { HEADLINE } from './Headline';

export function UsageSkeleton() {
  return (
    <div role="status" lang="en">
      <span className="sr-only">Loading usage…</span>
      <div aria-hidden>
        <div className="grid grid-cols-2 gap-x-8 gap-y-5 sm:grid-cols-4">
          {HEADLINE.map((item) => (
            <Bone key={item.metric} className="h-[4.5rem]" />
          ))}
        </div>
        <Bone className="mt-6 h-64" />
        <div className="mt-8 grid grid-cols-[repeat(auto-fit,minmax(min(100%,26rem),1fr))] gap-x-8 gap-y-8">
          <Bone className="h-48" />
          <Bone className="h-48" />
        </div>
      </div>
    </div>
  );
}
