import { shortId } from '@/lib/shortId';

/** Admin reads never return prompt text, so a title taken from the prompt is not here either. */
const WHY =
  'Admin pages show a title only when the agent generated it or the owner set it, never one taken from the prompt.';

export const UNTITLED = 'Untitled';

/** A task's title. One without a title has its ID in the line under it. */
export function TaskTitle({ title }: { title: string | null | undefined }) {
  return title ? <>{title}</> : <span title={WHY}>{UNTITLED}</span>;
}

interface Named {
  title?: string | null;
  /** Null where no task is recorded. */
  id: string | null;
}

/** The end of the ID of a task that has no title, before what else the line under its name says. */
export function UntitledId({ title, id }: Named) {
  return title || !id ? null : (
    <>
      <span title={id}>{shortId(id)}</span>
      {' · '}
    </>
  );
}

/** A task where its name stands alone, as in the label of a button. */
export const taskName = ({ title, id }: Named) => title ?? [UNTITLED, id].filter(Boolean).join(' ');
