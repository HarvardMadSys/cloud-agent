import { english } from '../english';

export const sshServersEn = english({
  'ssh.risk':
    'An agent can read a server’s key and run any command its user may run. Use a separate low-privilege user.',
  'ssh.empty': 'No servers yet.',
  'ssh.unconfigured':
    'SSH servers need the deployment’s credential encryption key. Ask an administrator.',
  'ssh.loadFailed': 'Could not load SSH servers.',
  'ssh.statusReady': 'Ready',
  'ssh.check': 'Check connection',
  'ssh.manage': 'Manage',
  'ssh.edit': 'Edit',
  'ssh.rotate': 'New key',
  'ssh.delete': 'Delete',
  'ssh.deleteConfirm':
    'Delete {name}? Tasks lose access at once. Remove its key from the server’s ~/.ssh/authorized_keys too.',
  'ssh.deleted': '{name} deleted. Remove its key line from the server’s authorized_keys.',
  'ssh.formAddTitle': 'Add SSH server',
  'ssh.formEditTitle': 'Edit {name}',
  'ssh.name': 'Name',
  'ssh.nameHint': 'What the agent types after ssh, for example gpu',
  'ssh.nameRule':
    '2 to 32 characters: lowercase letters, digits and hyphens, starting with a letter.',
  'ssh.address': 'Address',
  'ssh.addressHint': 'Host name or public IPv4 address',
  'ssh.port': 'Port',
  'ssh.username': 'Username',
  'ssh.usernameRule':
    'Up to 32 characters: letters, digits, dots, underscores and hyphens, not starting with a hyphen.',
  'ssh.note': 'Note for the agent (optional)',
  'ssh.notePlaceholder': 'For example: A100 box, data in /data',
  'ssh.userRisk':
    'Use a separate low-privilege user: an agent can run any command this user may run.',
  'ssh.reachChanged': 'Changing the address, port or username needs a new check.',
  'ssh.save': 'Save',
  'ssh.cancel': 'Cancel',
  'ssh.close': 'Close',
  'ssh.checkTitle': 'Check {name}',
  'ssh.stepInstall': '1. On the server, run this as {user}',
  'ssh.copy': 'Copy',
  'ssh.copied': 'Copied',
  'ssh.copyFailed': 'Could not copy. Select the command and copy it.',
  'ssh.stepScan': '2. Read the server’s host key',
  'ssh.scan': 'Read host key',
  'ssh.scanning': 'Reading…',
  'ssh.addressFound': 'Address: {address}',
  'ssh.stepConfirm': '3. Confirm the fingerprint is the server’s',
  'ssh.fingerprintHint': 'On the server, run: {command}',
  'ssh.verify': 'Confirm and test login',
  'ssh.verifying': 'Logging in…',
  'ssh.verified': '{name} is ready. Turn it on for a task from the + menu.',
  'ssh.rotateHint':
    'Install the new key, then test it. The old key keeps working until the new one logs in; remove the old line afterwards.',
  'ssh.testNewKey': 'Test the new key',
});
