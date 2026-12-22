// Teams: the Teams settings page, its members, roles, invitations and
// requests to join, and the page an invitation link opens. Counts that read
// differently for one are in `./counts.ts`.

export const teamsEn = {
  'teams.title': 'Teams',
  'teams.description':
    'Invite the people you work with. An owner or admin reviews each request to join.',
  'teams.signIn': 'Sign in to see your teams.',
  'teams.pendingTitle': 'Waiting for approval',
  'teams.loadFailed': 'Teams could not be loaded.',
  'teams.retry': 'Retry',
  'teams.loading': 'Loading…',
  'teams.empty':
    'You are not in any team yet. Create one, or open an invitation link someone sent you.',
  'teams.listLabel': 'Your teams',
  'teams.role.owner': 'Owner',
  'teams.role.admin': 'Admin',
  'teams.role.member': 'Member',
  'teams.cancel': 'Cancel',
  'teams.create.label': 'New team',
  'teams.create.placeholder': 'Team name',
  'teams.create.submit': 'Create team',
  'teams.create.saving': 'Creating…',
  'teams.rename.label': 'Team name',
  'teams.rename.save': 'Save name',
  'teams.members.title': 'Members',
  'teams.members.you': '(you)',
  'teams.members.more': 'More actions for {name}',
  'teams.members.makeOwner': 'Make owner',
  'teams.members.makeAdmin': 'Make admin',
  'teams.members.revokeAdmin': 'Remove admin role',
  'teams.members.confirmAdmin': 'Make {name} an admin?',
  'teams.members.adminHelp':
    'Admins can rename the team, manage invitations, review requests and remove ordinary members. Only the owner can change roles, transfer ownership or delete the team.',
  'teams.members.confirmRevokeAdmin': 'Remove admin role from {name}?',
  'teams.members.revokeAdminHelp':
    'They remain a member. Their open invitation links and pending requests will be closed.',
  'teams.members.remove': 'Remove',
  'teams.members.confirmTransfer': 'Make {name} the owner?',
  'teams.members.confirmTransferHelp':
    'You stay in the team as a member. Open invitation links and pending requests are closed; the new owner sends new ones.',
  'teams.members.confirmRemove': 'Remove {name} from the team?',
  'teams.members.confirmRemoveHelp':
    'They lose access right away. To come back they need a new invitation and your approval.',
  'teams.requests.title': 'Join requests',
  'teams.requests.empty': 'No one is waiting to join.',
  'teams.requests.approve': 'Approve',
  'teams.requests.decline': 'Decline',
  'teams.invitations.title': 'Invitation links',
  'teams.invitations.create': 'Create invitation link',
  'teams.invitations.help':
    'Each link works once, for 24 hours. Opening it only asks to join; you still approve each request here.',
  'teams.invitations.empty': 'No invitation links yet.',
  'teams.invitations.linkLabel': 'New invitation link',
  'teams.invitations.linkHelp':
    'Copy it now and send it yourself — it is shown only once. Anyone who has it can ask to join until someone uses it.',
  'teams.invitations.copy': 'Copy link',
  'teams.invitations.copied': 'Copied',
  'teams.invitations.done': 'Done',
  'teams.invitations.lost':
    'That link was already created but cannot be shown again. Revoke it below and create a new one.',
  'teams.invitations.created': 'Created {created}',
  'teams.invitations.expires': 'expires {expires}',
  'teams.invitations.revoke': 'Revoke',
  'teams.invitations.status.open': 'Not used yet',
  'teams.invitations.status.claimed': 'Used',
  'teams.invitations.status.revoked': 'Revoked',
  'teams.invitations.status.expired': 'Expired',
  'teams.invitations.status.pending': 'Waiting for your approval',
  'teams.invitations.status.approved': 'Accepted',
  'teams.invitations.status.declined': 'Declined',
  'teams.invitations.status.cancelled': 'Cancelled',
  'teams.leave.action': 'Leave team',
  'teams.leave.confirm': 'Leave {team}?',
  'teams.leave.help': 'You lose access right away. To come back you need a new invitation.',
  'teams.leave.ownerHelp': 'To leave a team you own, make another member the owner first.',
  'teams.delete.action': 'Delete team',
  'teams.delete.confirm': 'Delete {team}?',
  'teams.delete.help':
    'Every member loses access and open invitation links stop working. This cannot be undone.',
  'teams.error.alreadyMember': 'You are already a member of this team.',
  'teams.error.alreadyOwner': 'You already own this team.',
  'teams.error.applicantNotAdmitted': 'This account cannot use Agent right now, so it cannot join.',
  'teams.error.forbidden': 'Your team role does not allow this action.',
  'teams.error.invitationClosed': 'This invitation has already been used.',
  'teams.error.invitationLimit':
    'This team has too many open invitation links. Revoke one before creating another.',
  'teams.error.invitationUnavailable':
    'This invitation link is no longer valid. Ask an owner or admin for a new one.',
  'teams.error.noLongerMember':
    'You are no longer a member of this team. Ask an owner or admin for a new invitation link.',
  'teams.error.notFound': 'This team or member no longer exists, or you are no longer in it.',
  'teams.error.ownerCannotLeave': 'Make another member the owner, or delete the team, first.',
  'teams.error.ownerNotAdmitted':
    'This member cannot use Agent right now, so they cannot own the team.',
  'teams.error.requestClosed': 'This request was already decided or withdrawn.',
  'teams.error.requestExpired': 'This request expired with its link. Send a new invitation.',
  'teams.error.requestPending':
    'You already asked to join this team. Wait for an owner or admin to review it.',
  'teams.error.revisionConflict': 'This team changed in the meantime. Check it and try again.',
  'teams.error.teamFull': 'This team has reached its member limit.',
  'teams.error.teamLimit': 'You already own the maximum number of teams.',
  'teams.error.unavailable': 'Account access cannot be confirmed right now. Try again shortly.',
  'teams.error.generic': 'Something went wrong. Try again.',
  'teams.join.title': 'Join a team',
  'teams.join.eyebrow': 'TEAM INVITATION',
  'teams.join.heading.pending': 'Request sent',
  'teams.join.heading.approved': 'Welcome to the team',
  'teams.join.heading.declined': 'Request not approved',
  'teams.join.heading.cancelled': 'Invitation withdrawn',
  'teams.join.heading.expired': 'Invitation expired',
  'teams.join.invitedBy': 'Invited by {inviter}',
  'teams.join.pendingBadge': 'Awaiting approval',
  'teams.join.expires': 'Valid until {expires}',
  'teams.join.closeHint': 'You can close this page. Your request stays active.',
  'teams.join.checking': 'Checking…',
  'teams.join.explain':
    'Send a request to join. An owner or admin will review it before you become a member.',
  'teams.join.request': 'Ask to join',
  'teams.join.requesting': 'Sending…',
  'teams.join.signInFirst': 'Sign in first. You will come back here to finish.',
  'teams.join.signIn': 'Sign in',
  'teams.join.noLink':
    'This page needs an invitation link. Open the full link you were sent, in this browser tab.',
  'teams.join.noAccess': 'Your account cannot use Agent yet, so it cannot join a team.',
  'teams.join.theOwner': 'a team manager',
  'teams.join.state.pending':
    'An owner or admin will review your request. Once approved, this team will appear in your team list.',
  'teams.join.state.approved':
    'Your request was approved. You can now find this team in your team list.',
  'teams.join.state.declined':
    'Your request was declined. Contact the person who invited you if you think this was a mistake.',
  'teams.join.state.cancelled':
    'This invitation is no longer active. Ask an owner or admin for a new link.',
  'teams.join.state.expired':
    'This invitation expired before your request was approved. Ask for a new link to try again.',
  'teams.join.checkAgain': 'Refresh status',
  'teams.join.openTeams': 'Go to Teams',
};
