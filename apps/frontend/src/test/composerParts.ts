// The parts New task loads on demand. A test that opens one imports this, so that the code is
// there before the test: on a busy machine a first load can outlast the time a query waits.
import '@/components/features/agents/composer/CreateRepositoryDialog';
import '@/components/features/agents/composer/ModelConnectionNotice';
import '@/components/features/agents/composer/PromptRewrite';
import '@/components/features/agents/composer/RepositoryPanel';
import '@/components/features/agents/composer/SourceControlNotice';
import '@/components/features/agents/composer/TaskAccount';
import '@/components/features/agents/composer/UserHomeInsights';
import '@/components/features/agents/SubscriptionMark';
