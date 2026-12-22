import type { sectionHeadsEn } from './sectionHeads';

export const sectionHeadsZhCN: Record<keyof typeof sectionHeadsEn, string> = {
  'settings.personalDescription': '管理你的个人资料和通知。',
  'settings.models.description': '任务可以使用的模型。',
  'settings.memory.description':
    'Agent 在任务中记下的长期规则，以及你自己写的规则。之后的每个任务都会遵守。',
  'settings.shortcuts.description':
    '自定义导航快捷键。修改立即生效，并为当前账号保存在此浏览器中。',
  'settings.pluginsDescription': '连接 MCP 服务器，管理 Agent 可使用的技能。',
  'settings.integrationsDescription': '连接代码托管账号，管理仓库访问权限。',
  'settings.helpDescription': '连接模型和仓库、准备环境，然后开始你的第一个任务。',
  'settings.usage.description': '你的容器、它们现在用了多少资源，以及一段时间内你的工作用了多少。',
  'security.description': '管理登录方式和密码，或删除账号。',
  'ssh.description':
    '让 Agent 用 ssh、scp、rsync 连接你自己的 Linux 服务器。平台为每台服务器生成一把专用密钥，你把公钥加到服务器上。',
  'ssh.add': '添加服务器',
  'environment.description':
    '把一个仓库的准备方式保存下来：变量、安装和启动脚本、常用命令。之后每个新任务都会自动准备好。',
  'teams.description': '邀请一起工作的人加入团队，由 Owner 或管理员审核加入申请。',
  'teams.create.label': '新建团队',
  'adminAccounts.section': '用户',
};
