// The code of the task page's panels and of its file viewers, which a page loads when one is first
// shown. A test file that opens one imports this, after `jobDetailPage` where it uses that. Without
// it the first test to open a panel loads the code inside a `findBy…`, whose 5 s run out on a busy
// host.
import '@/components/features/agents/context/ContextView';
import '@/components/features/agents/conversation/SideChat';
import '@/components/features/agents/environment/WorkspaceEnvironment';
import '@/components/features/agents/job-detail/GitPanel';
import '@/components/features/agents/trajectory/TrajectoryInspector';
import '@/components/features/agents/trajectory/TrajectoryView';
import '@/components/features/agents/workspace/RecordedDiffPanel';
import '@/components/features/agents/workspace/TerminalWorkspace';
import '@/components/features/agents/workspace/WorkspaceFiles';
import '@/components/features/agents/workspace/WorkspaceMarkdown';
import '@/components/features/agents/workspace/WorkspaceNotebook';
import '@/components/features/agents/workspace/WorkspaceTable';
