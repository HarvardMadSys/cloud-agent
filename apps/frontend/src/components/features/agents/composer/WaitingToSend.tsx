import { Button } from '@/components/ui/Button';
import { useT } from '@/components/providers';
import type { WaitingSend } from './useMessageSend';

/** A message that goes once the server is back, and the way to have it in the box again. */
export function WaitingToSend({ waiting }: { waiting: WaitingSend }) {
  const t = useT();
  return (
    <>
      {t('transcript.waitsForConnection')}
      <Button look="ghost" size="sm" onClick={waiting.takeBack}>
        {t('transcript.takeBack')}
      </Button>
    </>
  );
}

/** Below a message box that still has the message, which cannot be changed there until Edit. */
export function WaitingInBox({
  waiting,
  className = '',
}: {
  waiting: WaitingSend | null;
  className?: string;
}) {
  // Mounted, empty, before any send: a status that appears already filled is not announced.
  return (
    <p
      role="status"
      className={`flex items-center gap-1 text-[13px] text-secondary ${waiting ? 'mt-1' : ''} ${className}`}
    >
      {waiting ? <WaitingToSend waiting={waiting} /> : null}
    </p>
  );
}
