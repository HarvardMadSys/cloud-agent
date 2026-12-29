import { DocumentTitle } from '@/components/ui/DocumentTitle';
import { TaskComposer } from '@/components/features/agents/composer/TaskComposer';
import { TaskPageAhead } from './TaskPageAhead';

interface AgentsPageProps {
  searchParams?: Promise<{ repo?: string | string[] }>;
}

export default async function AgentsPage({ searchParams }: AgentsPageProps) {
  const repo = (await searchParams)?.repo;
  return (
    <>
      <DocumentTitle title={{ key: 'sidebar.newTask' }} />
      <TaskPageAhead />
      <TaskComposer initialRepo={typeof repo === 'string' ? repo : undefined} />
    </>
  );
}
