import '@/lib/i18n/dictionaries/sandboxIncidents';
import { say, translate, type Message, type TranslationKey } from '@/lib/i18n/translate';

const LINES: Partial<Record<string, TranslationKey>> = {
  out_of_memory: 'sandboxIncident.outOfMemory',
  container_exited: 'sandboxIncident.exited',
  archive_too_large: 'sandboxIncident.tooLargeToKeep',
  checkpoint_too_large: 'sandboxIncident.tooLargeToKeep',
  checkpoint_no_space: 'sandboxIncident.noRoomToKeep',
  checkpoint_failed: 'sandboxIncident.notKept',
};

function toolServerFailed(alias: unknown, crashed: boolean): Message {
  if (typeof alias === 'string' && alias) {
    const key = crashed ? 'sandboxIncident.toolServerExited' : 'sandboxIncident.toolServerFailed';
    return { key, vars: { alias } };
  }
  return {
    key: crashed ? 'sandboxIncident.aToolServerExited' : 'sandboxIncident.aToolServerFailed',
  };
}

/**
 * The line for a `sandbox_incident` event ("Sandbox incidents" in docs/developer/operations.md);
 * an unknown kind reads generically.
 */
export function sandboxIncidentMessage(payload: Record<string, unknown>): Message {
  const kind = typeof payload.incident === 'string' ? payload.incident : '';
  if (kind === 'mcp_server_failed') {
    return toolServerFailed(payload.alias, payload.server_phase === 'crashed');
  }
  const key = Object.hasOwn(LINES, kind) ? LINES[kind] : undefined;
  return { key: key ?? 'sandboxIncident.unknown' };
}

/** The same line in English, which rows are compared and kept by. */
export function sandboxIncidentText(message: Message): string {
  return say((key, vars) => translate('en', key, vars), message);
}
