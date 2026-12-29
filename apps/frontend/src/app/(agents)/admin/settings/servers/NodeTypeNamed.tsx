import { Button } from '@/components/ui/Button';
import { Callout } from '@/components/ui/Callout';

import { namedNodeType, withoutNodeType } from './nodeTypes';

/** Says that the parameters name a node type, so that the list is not used, and undoes it. */
export function NodeTypeNamed({
  parameters,
  parameter,
  onChange,
}: {
  /** The template's parameters, a JSON object, as they are on screen. */
  parameters: string;
  /** The one that names the node type. */
  parameter: string;
  onChange: (parameters: string) => void;
}) {
  const named = namedNodeType(parameters, parameter);
  if (!named) return null;
  return (
    <Callout className="my-3 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 text-sm leading-6">
      <span className="min-w-0 flex-[1_1_16rem] [overflow-wrap:anywhere]">
        Parameters asks for {named}, so the list of node types is not used.
      </span>
      <Button size="sm" onClick={() => onChange(withoutNodeType(parameters, parameter))}>
        Use the list
      </Button>
    </Callout>
  );
}
