import type { ReactNode } from 'react';

import { Outlined } from '../outlines';
import { SubjectOutline } from './SubjectGroups';

/** A subject once it can be drawn. One that takes the place of another keeps the same outline. */
export function SubjectRead({ loading, children }: { loading: boolean; children?: ReactNode }) {
  return (
    <Outlined
      name="admin:settings"
      loading={loading}
      label="Loading settings…"
      outline={<SubjectOutline />}
    >
      {children}
    </Outlined>
  );
}
