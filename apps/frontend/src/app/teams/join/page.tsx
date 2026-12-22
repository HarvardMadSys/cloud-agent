// Outside `(agents)`: the shell's sign-in redirect would drop the invitation link's fragment before
// `JoinTeamView` could keep it.
import { JoinTeamView } from '@/components/features/teams/JoinTeamView';

export default function JoinTeamPage() {
  return <JoinTeamView />;
}
