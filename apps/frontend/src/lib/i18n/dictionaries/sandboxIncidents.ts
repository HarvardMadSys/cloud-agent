import { english } from '../english';

export const sandboxIncidentsEn = english({
  'sandboxIncident.outOfMemory':
    'The environment ran out of memory, and some processes were stopped.',
  'sandboxIncident.exited':
    'The environment stopped unexpectedly. It starts again with your next message.',
  'sandboxIncident.toolServerFailed': '{alias} could not start, so its tools were not available.',
  'sandboxIncident.toolServerExited':
    '{alias} stopped unexpectedly. It starts again when it is next used.',
  'sandboxIncident.aToolServerFailed':
    'A tool server could not start, so its tools were not available.',
  'sandboxIncident.aToolServerExited':
    'A tool server stopped unexpectedly. It starts again when it is next used.',
  'sandboxIncident.tooLargeToKeep':
    'The environment is too large for a copy to be kept. If its server shuts down, its files are lost. Push or download the work you need.',
  'sandboxIncident.noRoomToKeep':
    'Its server had no room to keep a copy of the environment. If the server shuts down, its files are lost. Push or download the work you need.',
  'sandboxIncident.notKept':
    'No copy of the environment could be kept. If its server shuts down, its files are lost. Push or download the work you need.',
  'sandboxIncident.unknown': 'Something went wrong in the environment.',
});
