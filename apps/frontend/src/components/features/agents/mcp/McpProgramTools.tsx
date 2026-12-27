import { Disclosure } from '@/components/ui/Disclosure';
import Link from 'next/link';
import { useT } from '@/components/providers';
import type { McpCapabilityApi } from '@/lib/api/mcp';
import '@/lib/i18n/dictionaries/mcpSession';

/**
 * A program runs with the agent and its calls are not held for approval, so there is no policy to
 * set.
 */
export function McpProgramTools({ capabilities }: { capabilities: McpCapabilityApi[] }) {
  const t = useT();
  return (
    <Disclosure
      className="mt-3"
      summary={t('attach.tools')}
      summaryClassName="text-xs text-secondary"
    >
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
  const t = useT();
  return (
    <p className="mt-2 text-xs text-secondary">
      {program ? (
        t('mcpSession.programTools')
      ) : (
        <>
          {t('mcpSession.noTools')}{' '}
          <Link href="/settings/plugins" className="underline">
            {t('mcpSession.refreshConnection')}
          </Link>
        </>
      )}
    </p>
  );
}
