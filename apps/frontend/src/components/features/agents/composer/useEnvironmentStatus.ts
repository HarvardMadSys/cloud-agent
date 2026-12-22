import { useCallback, useState } from 'react';

type EnvironmentStatus = 'loading' | 'ready' | 'error';

/**
 * Whether the chosen repository's environments have arrived. The EnvironmentPicker reports from an
 * effect, so the render that switches repository still holds the previous one's report: a report is
 * kept with its repository, and any other repository reads as loading.
 */
export function useEnvironmentStatus(repo: string) {
  const [report, setReport] = useState<{ repo: string; status: EnvironmentStatus }>({
    repo,
    status: 'loading',
  });
  const onStatusChange = useCallback(
    (status: EnvironmentStatus) => setReport({ repo, status }),
    [repo],
  );
  const status: EnvironmentStatus = report.repo === repo ? report.status : 'loading';
  return [status, onStatusChange] as const;
}
