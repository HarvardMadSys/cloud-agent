import type { ReactNode } from 'react';

import { About } from '@/components/ui/About';
import { Button, buttonClass } from '@/components/ui/Button';
import { CopyButton } from '@/components/ui/CopyButton';
import { Fact, Facts } from '@/components/ui/Facts';
import { UrlText } from '@/components/ui/UrlText';

import { LearnMore } from '../LearnMore';
import type { Saved, SettingField } from './types';
import { allowedInWords, isChange, rolloutInWords, valueInWords } from './words';

const SMALL = 'px-2.5 text-xs';

interface SettingInfoProps {
  field: SettingField;
  saved: Saved;
  /** Its address in the console, for a link to give to somebody. */
  link?: string;
  onReset: () => void;
  /** Gives the server a value of its own, the one that it has from every server. */
  onKeep?: () => void;
  /** Opens every value it had. */
  onHistory?: () => void;
  /** When it was changed last, and by whom. */
  lastChange?: ReactNode;
  className?: string;
}

/** What is seldom done with a setting, under its notes. */
function InfoActions({
  field,
  saved,
  link,
  onReset,
  onKeep,
  onHistory,
  close,
}: SettingInfoProps & { close: () => void }) {
  const secret = field.kind === 'secret';
  const act = (action: () => void) => () => {
    close();
    action();
  };
  const reset = secret
    ? 'Remove'
    : saved.everyServer === undefined
      ? 'Use default'
      : 'Use the value for every server';
  return (
    <>
      {onHistory ? (
        <Button look="ghost" onClick={act(onHistory)} className={SMALL}>
          History
        </Button>
      ) : null}
      {canReset(field, saved) ? (
        <Button
          look="ghost"
          onClick={act(onReset)}
          className={secret ? `${SMALL} !text-status-error` : SMALL}
        >
          {reset}
        </Button>
      ) : null}
      {onKeep ? (
        <Button look="ghost" onClick={act(onKeep)} className={SMALL}>
          Keep this value here
        </Button>
      ) : null}
      {link ? (
        <CopyButton
          text={link}
          label="Copy link"
          copiedLabel="Copied"
          className={`${buttonClass('ghost')} ${SMALL} ml-auto`}
        />
      ) : null}
    </>
  );
}

const canReset = (field: SettingField, saved: Saved) =>
  field.readOnly === undefined && isChange(field, saved, null);

/** Where on the servers the value is used, and what they have instead. */
function OnServers({ field, saved }: Pick<SettingInfoProps, 'field' | 'saved'>) {
  const { everyServer, ownOn, rollout } = saved;
  return (
    <>
      {everyServer === undefined ? null : (
        <Fact label="Every server">{valueInWords(field, everyServer)}</Fact>
      )}
      {ownOn?.length ? (
        <Fact label="Own value on">
          {ownOn.map(({ server, value }) => `${server}: ${valueInWords(field, value)}`).join(', ')}
        </Fact>
      ) : null}
      {rollout ? <Fact label="In use on">{rolloutInWords(rollout)}</Fact> : null}
    </>
  );
}

/**
 * The (i) beside a setting's name: what it does, what it may be, and what is seldom done with it.
 */
export function SettingInfo(props: SettingInfoProps) {
  const { field, saved, link, onKeep, onHistory, lastChange, className } = props;
  const { description, guide } = field;
  const allowed = allowedInWords(field);
  const acts = canReset(field, saved) || link || onKeep || onHistory;
  return (
    <About
      name={field.label}
      className={className}
      actions={acts ? (close) => <InfoActions {...props} close={close} /> : undefined}
    >
      {description || guide ? (
        <p>
          {description ? <UrlText>{description}</UrlText> : null}
          {description && guide ? ' ' : null}
          {guide ? <LearnMore guide={guide} about={field.label} /> : null}
        </p>
      ) : null}
      <Facts look="small">
        {field.kind === 'secret' ? null : (
          <Fact label="Default">{valueInWords(field, field.default)}</Fact>
        )}
        <OnServers field={field} saved={saved} />
        {allowed ? <Fact label="Allowed">{allowed}</Fact> : null}
        {field.appliesTo ? <Fact label="Applies to">{field.appliesTo}</Fact> : null}
        {lastChange ? <Fact label="Changed">{lastChange}</Fact> : null}
        <Fact label="Key">
          <code className="font-mono">{field.key}</code>
        </Fact>
      </Facts>
    </About>
  );
}
