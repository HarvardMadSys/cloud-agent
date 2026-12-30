import { Bone } from '@/components/ui/Bone';

/** A short ID, with the brackets it may stand in: `(…K8W9YZ)`. A line would end after the dots. */
const SHORT_ID = /(\(?…\w+\)?)/;

const wholeIds = (words: string) =>
  words.split(SHORT_ID).map((part, index) =>
    index % 2 ? (
      <span key={index} className="whitespace-nowrap">
        {part}
      </span>
    ) : (
      part
    ),
  );

/** Words with a name in them. While it is `coming`, a bone for them, and the ID in what is said. */
export function ComingName({
  coming,
  className,
  keepsLines = false,
  children,
}: {
  coming: boolean;
  className: string;
  /** Whether the words have more than one line in a narrow place. Their outline is then as high. */
  keepsLines?: boolean;
  children: string;
}) {
  if (!coming) return keepsLines ? wholeIds(children) : children;
  if (keepsLines)
    return (
      <span className="relative block">
        <span className="opacity-0">{wholeIds(children)}</span>
        <Bone className={`absolute left-0 top-[5px] h-2.5 ${className}`} />
      </span>
    );
  return (
    <>
      <Bone className={`inline-block h-2.5 align-middle ${className}`} />
      <span className="sr-only">{children}</span>
    </>
  );
}
