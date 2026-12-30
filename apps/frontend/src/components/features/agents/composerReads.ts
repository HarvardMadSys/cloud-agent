// What the message box's menus list and Settings manages. In a file of their own, as New task loads
// it with its first scripts and `accountReads.ts` brings the rest of Settings.

import { listSkills } from '@/lib/api/skills';
import { listSshServers } from '@/lib/api/sshServers';
import { keptRead } from '@/lib/query/keptRead';

/** The same answer as `useSkillLibrary` keeps. */
export const skills = keptRead('skills', () => listSkills());
export const sshServers = keptRead('ssh-servers', () => listSshServers());
