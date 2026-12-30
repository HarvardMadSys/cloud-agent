import type { starterTasksEn } from './starterTasks';

export const starterTasksZhCN: Record<keyof typeof starterTasksEn, string> = {
  'starterTasks.scratch': '在空白项目里试一个',
  'starterTasks.repository': '在 {repo} 上试一个',
  'starterTasks.ownCode': '用你的代码试一个',
  'starterTasks.added': '例子已填入任务框，按「运行」开始。',
  'starterTasks.game.title': '做一个贪吃蛇游戏',
  'starterTasks.game.task':
    '做一个能在浏览器里玩的贪吃蛇游戏，全部写在 snake.html 一个文件里。确认它能正常运行，再截一张图存为 snake.png。',
  'starterTasks.chart.title': '画一年的销售图表',
  'starterTasks.chart.task':
    '编一份全年每月的销售数据，存为 sales.csv。画成折线图存为 sales.png，再告诉我哪里值得注意。',
  'starterTasks.script.title': '找出重复文件',
  'starterTasks.script.task':
    '写一个 Python 脚本，找出文件夹里的重复文件。用几个小的文本文件试一下，把输出给我看。',
  'starterTasks.explain.title': '讲解这个项目',
  'starterTasks.explain.task':
    '讲讲这个项目是做什么的、代码怎么组织、应该从哪里读起。不要改动任何文件。',
  'starterTasks.bug.title': '找一个 bug',
  'starterTasks.bug.task':
    '在这个项目里找一个可能的 bug，告诉我它在哪里、你会怎么修。不要改动任何文件。',
  'starterTasks.test.title': '补一个测试',
  'starterTasks.test.task': '找一个重要但没有测试的函数，给它补一个测试，运行，并把结果给我看。',
};
