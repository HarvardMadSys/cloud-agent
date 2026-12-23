import { Bone } from '@/components/ui/Bone';

export function RowsSkeleton({ rows }: { rows: number }) {
  return (
    <div className="space-y-2 py-2" aria-hidden>
      {Array.from({ length: rows }, (_, index) => (
        <Bone key={index} className="h-7" />
      ))}
    </div>
  );
}
