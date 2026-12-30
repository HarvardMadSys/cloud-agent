import type { adminPagesEn } from './adminPages';

export const adminPagesZhCN: Record<keyof typeof adminPagesEn, string> = {
  'adminPages.overview': '概览 总览 首页 状态',
  'adminPages.users': '用户 账号 审批 注册申请 成员',
  'adminPages.teams': '团队 成员',
  'adminPages.announcements': '公告 通知 邮件 收件人',
  'adminPages.usage': '用量 令牌 费用 成本 统计 导出',
  'adminPages.audit': '审计 日志 操作记录 变更',
  'adminPages.servers': '服务器 机器 主机 节点 容量 租约',
  'adminPages.sandboxes': '沙箱 沙盒 容器 工作区',
  'adminPages.agents': '智能体 版本 软件包',
  'adminPages.models': '模型 服务商 连接 密钥 价格 预算',
  'adminPages.activity': '活动 任务 轮次 会话 失败 错误',
  'adminPages.measurements': '测量 启动 耗时 延迟 性能',
  'adminPages.database': '数据库 备份 数据表 存储',
  'adminPages.security': '安全 检查 管理员 令牌',
  'adminPages.settings': '设置 配置 选项',
};
