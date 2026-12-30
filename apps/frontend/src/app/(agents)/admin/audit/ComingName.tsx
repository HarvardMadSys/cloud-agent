import { Bone } from '@/components/ui/Bone';

/** Words with a name in them that is still read: a bone for them, and the ID in what is said. */
export function ComingName({ className, children }: { className: string; children: string }) {
  return (
    <>
      <Bone className={`inline-block h-2.5 align-middle ${className}`} />
      <span className="sr-only">{children}</span>
    </>
  );
}
