// The Chinese for `./sshServers.ts`. Only `./zh-CN.ts` imports it, so only
// readers of Chinese download it (see `../translate.ts`).

import type { sshServersEn } from './sshServers';

export const sshServersZhCN: Record<keyof typeof sshServersEn, string> = {
  'ssh.description':
    '让 Agent 用 ssh、scp、rsync 连接你自己的 Linux 服务器。平台为每台服务器生成一把专用密钥，你把公钥加到服务器上。',
  'ssh.risk':
    'Agent 能读到服务器的专用密钥，也能执行该账号能执行的任何命令。建议为平台单独建一个低权限账号。',
  'ssh.add': '添加服务器',
  'ssh.empty': '还没有服务器。',
  'ssh.unconfigured': '需要管理员先配置凭据加密密钥，才能添加 SSH 服务器。',
  'ssh.loadFailed': '无法加载 SSH 服务器。',
  'ssh.statusReady': '可用',
  'ssh.statusPending': '待检测',
  'ssh.statusFailed': '检测失败',
  'ssh.check': '检测连接',
  'ssh.manage': '管理',
  'ssh.edit': '编辑',
  'ssh.rotate': '更换密钥',
  'ssh.delete': '删除',
  'ssh.deleteConfirm':
    '删除 {name}？所有任务会立即失去访问权限。也请从服务器的 ~/.ssh/authorized_keys 中删除对应的公钥。',
  'ssh.deleted': '已删除 {name}。请从服务器的 authorized_keys 中删除对应的公钥。',
  'ssh.formAddTitle': '添加 SSH 服务器',
  'ssh.formEditTitle': '编辑 {name}',
  'ssh.name': '名称',
  'ssh.nameHint': 'Agent 连接时用的名字，例如 gpu',
  'ssh.address': '地址',
  'ssh.addressHint': '域名或公网 IPv4 地址',
  'ssh.port': '端口',
  'ssh.username': '用户名',
  'ssh.note': '给 Agent 的备注（可选）',
  'ssh.notePlaceholder': '例如：A100 训练机，数据在 /data',
  'ssh.reachChanged': '修改地址、端口或用户名后需要重新检测。',
  'ssh.save': '保存',
  'ssh.cancel': '取消',
  'ssh.close': '关闭',
  'ssh.checkTitle': '检测 {name}',
  'ssh.stepInstall': '1. 以 {user} 身份在服务器上运行',
  'ssh.copy': '复制',
  'ssh.copied': '已复制',
  'ssh.stepScan': '2. 读取服务器的主机密钥',
  'ssh.scan': '读取主机密钥',
  'ssh.scanning': '读取中…',
  'ssh.addressFound': '地址：{address}',
  'ssh.stepConfirm': '3. 确认指纹与服务器一致',
  'ssh.fingerprintHint': '在服务器上运行：{command}',
  'ssh.verify': '确认并测试登录',
  'ssh.verifying': '登录中…',
  'ssh.verified': '{name} 已可用。在任务的「+」菜单里打开即可使用。',
  'ssh.rotateHint':
    '先安装新密钥再测试。新密钥登录成功前旧密钥继续有效；成功后请删除旧的那行公钥。',
  'ssh.testNewKey': '测试新密钥',
};
