import type { mcpServiceEn } from './mcpService';

export const mcpServiceZhCN: Record<keyof typeof mcpServiceEn, string> = {
  'mcpService.github': '使用你的 GitHub 账号读取仓库、推送文件更改和创建拉取请求。',
  'mcpService.slack': '在你的 Slack 工作区中搜索对话、处理消息。',
  'mcpService.slackNote':
    'Slack 需要已注册的内部应用或 Marketplace 应用。请准备好它的 OAuth 客户端 ID 和客户端密钥，并登记登录时显示的回调 URL。',
  'mcpService.googleDrive': '在你的 Google Drive 中查找文件、处理文档。',
  'mcpService.googleDriveNote':
    'Google Drive MCP 需要加入 Workspace Developer Preview。连接之前，请在你的 Google Cloud 项目中启用 Drive API 和 Google Drive MCP API。',
  'mcpService.googleDriveClientNote':
    '请准备好 OAuth 客户端 ID 和客户端密钥，并登记登录时显示的回调 URL。',
  'mcpService.linear': '查找 issue、规划项目，让团队的工作保持最新。',
  'mcpService.notion': '搜索你的工作区，处理页面、文档和项目笔记。',
  'mcpService.context7': '查阅最新的库文档和代码示例。',
  'mcpService.playwright':
    '在沙箱浏览器中打开任务自己的 localhost 应用，点击、填写表单、读取页面并截图。',
  'mcpService.chromeDevtools': '在沙箱浏览器中调试页面：控制台消息、网络请求、性能跟踪和截图。',
  'mcpService.sandboxBrowserNote': '它操作的是对话及其 Fork 共用的浏览器。',

  'mcpService.startsWithChat': '此服务器随对话启动。对话使用过它之后，这里才会显示它的工具。',
  'mcpService.commandRefused': '此命令不能再在对话中运行。请编辑并保存，以查看需要更改的内容。',
  'mcpService.clientRequired': '此服务器不支持自动注册客户端。请提供客户端 ID。',
  'mcpService.clientAndSecretRequired': '此服务器不支持自动注册客户端。请提供客户端 ID 和密钥。',
  'mcpService.clientSecretMissing': '此授权服务器需要客户端密钥。请提供已注册客户端的密钥。',
  'mcpService.clientOutdated':
    '此服务器现在改用另一个授权服务器登录，已保存的客户端不再适用。请为新的授权服务器提供客户端 ID；如果有密钥，也请一并提供。',
  'mcpService.secretRequired':
    '此服务器要求已注册客户端的密钥，并且不允许自动注册。请提供客户端 ID 和密钥。',
  'mcpService.gitHubSignInUnavailable':
    '暂时无法在浏览器中登录 GitHub。请使用个人访问令牌，或让服务管理员启用此功能。',
  'mcpService.redirected': '此服务器把请求重定向到别处，而连接不会跟随重定向。',
  'mcpService.slashMissing':
    '此服务器的地址末尾需要斜杠。请移除此连接，然后用带斜杠的地址重新添加。',
  'mcpService.slashExtra':
    '此服务器的地址末尾不能有斜杠。请移除此连接，然后用不带斜杠的地址重新添加。',
  'mcpService.notProvided': '（未提供）',

  'mcpService.return.cancelled': 'GitHub 登录已取消，你可以重试。',
  'mcpService.return.incomplete': '返回的地址缺少 state 或 code。',
  'mcpService.return.needsSession': '请先登录发起此次授权的账号，再重新登录该服务器。',
  'mcpService.return.expired': '此次授权已过期、已被使用，或由另一个账号发起。',
  'mcpService.return.otherConnection': '此次授权不属于该连接。',
  'mcpService.return.removed': '该连接已被移除。',
  'mcpService.return.reconfigured': '该连接的配置已更改。',
  'mcpService.return.reconnected': '该连接已重新连接。',
  'mcpService.return.replaced': '此次授权已被更新的授权取代。',
  'mcpService.return.unreadable': '无法读取此次授权流程。',
  'mcpService.return.changed': '该连接在授权期间发生了变化。',
};
