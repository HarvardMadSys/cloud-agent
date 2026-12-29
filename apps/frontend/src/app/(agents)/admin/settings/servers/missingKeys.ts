import { categoryTabKey } from '../settingsOrganization';

const operations = (key: string) =>
  `/admin/settings?tab=${categoryTabKey('Operations')}#application-setting-${key}`;

/** Encrypts the credentials of accounts, keys and setups. */
export const ENCRYPTION_KEY = operations('compute_encryption_key');
/** Signs what hosts and workers send. */
export const SIGNING_KEY = operations('control_signing_secret');
