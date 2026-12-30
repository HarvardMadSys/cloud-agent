import { Button } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';

/** Says that the parameters name a node type, so that the list is not used, and undoes it. */
export function NodeTypeNamed({ type, onList }: { type: string; onList: () => void }) {
  return (
    <Callout className="my-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm leading-6">
      <span className="min-w-0 flex-[1_1_16rem] [overflow-wrap:anywhere]">
        Parameters asks for {type}, so the list of node types is not used.
      </span>
      <Button size="sm" onClick={onList}>
        Use the list
      </Button>
    </Callout>
  );
}
