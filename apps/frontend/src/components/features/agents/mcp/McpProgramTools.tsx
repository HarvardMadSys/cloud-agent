import { Disclosure } from '@/components/ui/Disclosure';
import Link from 'next/link';
import type { McpCapabilityApi } from '@/lib/api/mcp';

/**
 * A program runs with the agent and its calls are not held for approval, so there is no policy to
 * set.
 */
export function McpProgramTools({ capabilities }: { capabilities: McpCapabilityApi[] }) {
  return (
    <Disclosure className="mt-3" summary="Tools" summaryClassName="text-xs text-secondary">
      <ul className="mt-2 space-y-1">
        {capabilities
          .filter((item) => item.kind === 'tool')
          .map((item) => (
            <li key={item.name} className="text-xs text-gray-600 dark:text-gray-300">
              <span className="font-mono">{item.name}</span>
              {item.description ? (
                <span className="text-secondary"> · {item.description}</span>
              ) : null}
            </li>
          ))}
      </ul>
    </Disclosure>
  );
}

/** A program's tools appear once a chat uses it. */
export function McpNoToolsYet({ program }: { program: boolean }) {
  return (
    <p className="mt-2 text-xs text-secondary">
      {program ? (
        'Its tools appear once a task has used it.'
      ) : (
        <>
          No tools discovered yet.{' '}
          <Link href="/settings/plugins" className="underline">
            Refresh the connection
          </Link>
        </>
      )}
    </p>
  );
}
