// The note under a turn that started commands in the background with no end
// recorded (`conversation/TurnBackgroundCommands.tsx`).

export const backgroundCommandsEn = {
  'backgroundCommands.region': 'Commands started in the background',
  'backgroundCommands.title.one': '1 command started in the background',
  'backgroundCommands.title.other': '{count} commands started in the background',
  'backgroundCommands.openTerminal': 'Open Terminal',
  'backgroundCommands.output': 'Output: {path}',
  'backgroundCommands.more': '{count} more',
  'backgroundCommands.status.one':
    'This turn recorded no end for it, so it may still be running. It stops when the sandbox stops after a while without activity.',
  'backgroundCommands.status.other':
    'This turn recorded no end for them, so they may still be running. They stop when the sandbox stops after a while without activity.',
  'backgroundCommands.askAgent':
    'Only the agent can read its output file, so ask it for the output.',
  'backgroundCommands.checkTerminal': 'In the Terminal, ps -ef lists the processes still running.',
};
