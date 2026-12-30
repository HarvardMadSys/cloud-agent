// Words that find a setting beside what the server publishes of it.
import { agentName, KNOWN_AGENTS } from '../agents/agentNames';
import { CLOUD_ACCOUNTS, SERVER_SETUP, SSH_KEYS } from './servers/addresses';
import { NEW_SERVER_KEY } from './settingsInForms';
import { subjectHref } from './subjects';

/** Something in the settings that is not a published setting: a form or a list of its own. */
export interface SearchPlace {
  label: string;
  path: string;
  href: string;
  words: string;
  /** The names of the settings in its form, and the document that has them. */
  settings?: { of: string; words: string };
}

/** By the title of a subject or a group: the same in Chinese, for what the pages say in English. */
export const WORDS_OF_TITLES: Record<string, string> = {
  General: '常规 通用',
  Name: '名称 服务名称 组织',
  Addresses: '地址 网址 域名',
  Links: '链接 文档 状态页 联系方式',
  Mascot: '吉祥物 天气',
  'Sign-in': '登录',
  'Sign-up': '注册 审批 域名 白名单',
  'Terms of Service': '服务条款',
  Administrators: '管理员',
  'Staying signed in': '保持登录 会话',
  'Phone sign-in': '手机登录 短信',
  'Single sign-on': '单点登录',
  Captcha: '验证码 人机验证',
  'Attempt limits': '尝试次数 限制',
  'Phone code limits': '短信验证码 限制',
  'Email and SMS': '邮件 短信',
  Email: '邮件 邮箱 发件人',
  'Email templates': '邮件模板',
  'Text messages': '短信',
  'Tencent Cloud account': '腾讯云 账号',
  Tasks: '任务',
  'Limits per user': '每个用户 限制 并发 排队',
  Attachments: '附件 文件 上传',
  Skills: '技能',
  'VS Code': '编辑器 扩展',
  Goals: '目标',
  Recovery: '恢复 重试',
  Models: '模型',
  'Sign in with a model provider': '模型服务商 登录',
  'Own subscriptions': '订阅 自有订阅',
  Integrations: '集成',
  Repositories: '仓库 代码仓库',
  'Web search': '网页搜索 联网搜索',
  'GitHub and GitLab requests': '请求 超时',
  'MCP connections': '连接 超时',
  'MCP registry refresh': '注册表 刷新',
  Sandboxes: '沙箱 沙盒',
  'New sandboxes': '新沙箱 隔离',
  Size: '大小 处理器 内存 磁盘',
  Limits: '限制 时长',
  Archives: '归档 存档 备份 检查点',
  'Archive upload': '归档 上传',
  Terminals: '终端',
  'Files and commands': '文件 命令',
  'Server safety': '服务器 安全 磁盘空间',
  Servers: '服务器',
  'Agent packages': '智能体 软件包',
  'Connection to servers': '服务器 连接',
  'Auto-scaling': '自动扩缩容 自动伸缩',
  Security: '安全',
  Keys: '密钥',
  Network: '网络 代理',
  'Database access': '数据库 备份',
  'Alerts and logs': '告警 日志',
  Alerts: '告警 警报',
  Logs: '日志',
  'Alert timing': '告警 间隔',
  History: '历史',
};

const compute = (label: string, section: string, settings: string): SearchPlace => ({
  label,
  path: 'Servers',
  href: subjectHref('servers', `compute-setting-${section}`),
  words: 'settings initial duration hours lifetime 默认 服务器',
  settings: { of: 'compute', words: settings },
});

/** What the subjects hold beside published settings. */
export const SEARCH_PLACES: SearchPlace[] = [
  {
    label: 'Provided models',
    path: 'Models',
    href: '/admin/models',
    words:
      'model connections API key Base URL daily budget price per million tokens cost spend concurrency model relay usage 模型 提供的模型 本部署向所有账号提供的连接，以及它们的 key 列出的模型 预算 价格 用量',
  },
  {
    label: 'GitHub App',
    path: 'Integrations › GitHub',
    href: '/admin/settings/github-app',
    words: 'create replace application 创建 应用 集成',
  },
  ...KNOWN_AGENTS.map((runtime) => ({
    label: agentName(runtime),
    path: 'Agents',
    href: `/admin/agents#agent-version-${runtime}`,
    words: `${runtime} agent versions default version update install go back roll back 智能体 版本 更新`,
  })),
  {
    label: 'SSH key',
    path: 'Servers',
    href: NEW_SERVER_KEY,
    words: 'public key sign-in key authorized_keys 密钥 公钥 服务器',
  },
  {
    label: 'Cloud accounts',
    path: 'Servers',
    href: CLOUD_ACCOUNTS,
    words:
      'CloudLab Chameleon credential application credential API token add check remove 云 账号 凭据 服务器',
  },
  {
    label: 'SSH keys',
    path: 'Servers',
    href: SSH_KEYS,
    words: 'public key host keys authorized_keys fingerprint create add check 密钥 公钥 服务器',
  },
  {
    label: 'Server setup',
    path: 'Servers',
    href: SERVER_SETUP,
    words:
      'automatic setup manual setup prepare tunnel control plane this node ssh 部署 隧道 服务器',
    settings: {
      of: 'compute',
      words: 'servers prepared for sandbox networks DNS server blocked networks SSH address port',
    },
  },
  compute(
    'CloudLab defaults',
    'cloudlab',
    'project lease preferred node types template project template name profile SSH user',
  ),
  compute(
    'Chameleon defaults',
    'chameleon',
    'lease preferred node types image flavor network floating IP network SSH user',
  ),
  {
    // The setting that turns it on is called Auto-scaling.
    label: 'Auto-scaling settings',
    path: 'Auto-scaling',
    href: subjectHref('auto-scaling'),
    words:
      'autoscaling grow shrink pool cloud servers demand CloudLab Chameleon 自动扩缩容 自动伸缩 服务器',
    settings: {
      of: 'autoscaling',
      words: 'provider minimum maximum hosts scale down idle cooldown renewal expiry template',
    },
  },
  {
    label: 'Admin tokens',
    path: 'Security',
    href: '/admin/security#admin-tokens',
    words: 'create revoke API token automation ADMIN_TOKEN recovery 管理员 令牌 安全',
  },
];
