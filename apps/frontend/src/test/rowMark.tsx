import type { ShownRun } from '@/components/features/agents/shownRun';
import {
  ConversationStatusIcon,
  useRowState,
} from '@/components/features/agents/sidebar/ConversationStatusIcon';

/** A sidebar row's mark on its own, as the row draws it for `job`. */
export function RowMark({ job, ...news }: { job: ShownRun } & Parameters<typeof useRowState>[1]) {
  const { mark, label } = useRowState(job, news);
  return <ConversationStatusIcon mark={mark} label={label} />;
}
