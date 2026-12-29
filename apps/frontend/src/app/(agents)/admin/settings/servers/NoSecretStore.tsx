import Link from 'next/link';

import { Callout } from '@/components/ui/Callout';

import { TEXT_LINK } from '../../hosts/compute-ui';
import { ENCRYPTION_KEY } from './missingKeys';

/** Why nothing can be added: a credential is only kept encrypted. */
export function NoSecretStore() {
  return (
    <Callout as="p" role="alert" className="text-sm leading-6">
      Nothing can be added before the{' '}
      <Link href={ENCRYPTION_KEY} className={TEXT_LINK}>
        compute credential encryption key
      </Link>{' '}
      is set.
    </Callout>
  );
}
