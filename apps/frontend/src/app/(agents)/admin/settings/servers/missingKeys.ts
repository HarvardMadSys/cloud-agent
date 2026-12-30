// The settings that servers cannot do without.
import { settingHref } from '../subjects';

/** Encrypts the credentials of accounts, keys and setups. */
export const ENCRYPTION_KEY = settingHref('compute_encryption_key');
/** Signs what hosts and workers send. */
export const SIGNING_KEY = settingHref('control_signing_secret');
/** Without it the control plane has no CloudLab. */
export const CLOUDLAB_ADDRESS = settingHref('compute.cloudlab_api_url');
