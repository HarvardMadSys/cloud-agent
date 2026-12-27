import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';
import { SUGGESTIONS_ROOM } from './NewTaskHeading';

type Props = ComponentProps<typeof import('./UserHomeInsights').UserHomeInsights>;

const Insights = onDemand<Props>(
  () => import('./UserHomeInsights').then((module) => module.UserHomeInsights),
  (_, waiting) => (
    <div className={SUGGESTIONS_ROOM}>{waiting.retry ? <PartWaiting {...waiting} /> : null}</div>
  ),
);

/** Keep the composer in place without downloading suggestion chips for an empty profile. */
export function DeferredHomeInsights(props: Props) {
  const t = useT();
  if (props.loading) {
    return (
      <div className={SUGGESTIONS_ROOM}>
        <span className="sr-only" role="status">
          {t('home.suggestions.loading')}
        </span>
      </div>
    );
  }
  if (!props.error && !props.view?.suggestions?.length) {
    return props.reserve ? <div aria-hidden="true" className={SUGGESTIONS_ROOM} /> : null;
  }
  return <Insights {...props} />;
}
