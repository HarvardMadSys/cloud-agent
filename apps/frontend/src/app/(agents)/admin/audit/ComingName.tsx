import { Bone } from '@/components/ui/Bone';

/** Words with a name in them. While it is `coming`, a bone for them, and the ID in what is said. */
export function ComingName({
  coming,
  className,
  children,
}: {
  coming: boolean;
  className: string;
  children: string;
}) {
  if (!coming) return children;
  return (
    <>
      <Bone className={`inline-block h-2.5 align-middle ${className}`} />
      <span className="sr-only">{children}</span>
    </>
  );
}
