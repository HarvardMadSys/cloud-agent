import { english } from '../english';

// The examples under New task's box on a first visit. A `task` is what a press puts in the box. One
// for Scratch needs only what the sandbox image has (deploy/sandbox/Dockerfile.agent-sandbox) and
// leaves a file to look at; one for a repository changes nothing, or little.

export const starterTasksEn = english({
  'starterTasks.scratch': 'Try one in Scratch, an empty workspace',
  'starterTasks.repository': 'Try one on {repo}',
  'starterTasks.ownCode': 'Try one on your code',
  'starterTasks.added': 'The example is in the task box. Press Run to start it.',
  'starterTasks.game.title': 'Make a Snake game',
  'starterTasks.game.task':
    'Make a Snake game I can play in a browser, in one file named snake.html. Check that it works, and save a screenshot of it as snake.png.',
  'starterTasks.chart.title': 'Chart a year of sales',
  'starterTasks.chart.task':
    'Make up monthly sales for one year and save them as sales.csv. Draw them as a line chart in sales.png, and tell me what stands out.',
  'starterTasks.script.title': 'Find duplicate files',
  'starterTasks.script.task':
    'Write a Python script that finds duplicate files in a folder. Try it on a few small text files, and show me what it prints.',
  'starterTasks.explain.title': 'Explain this project',
  'starterTasks.explain.task':
    'Explain what this project does, how the code is organized and where to start reading. Do not change any files.',
  'starterTasks.bug.title': 'Look for a bug',
  'starterTasks.bug.task':
    'Look for one likely bug in this project. Show me where it is and how you would fix it. Do not change any files.',
  'starterTasks.test.title': 'Add a missing test',
  'starterTasks.test.task':
    'Find one important function that has no test. Add a test for it, run it, and show me the result.',
});
