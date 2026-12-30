// The parts of a message box that are loaded on demand, on New task and in a chat. A test that
// opens one imports this, so that the code is there before the test: on a busy machine a first load
// can outlast the time a query waits.
import '@/components/features/agents/composer/CreateRepositoryDialog';
import '@/components/features/agents/composer/ModelConnectionNotice';
import '@/components/features/agents/composer/PickerList';
import '@/components/features/agents/composer/PromptRewrite';
import '@/components/features/agents/composer/RepositoryPanel';
import '@/components/features/agents/composer/RunSettingsChoices';
import '@/components/features/agents/composer/SourceControlNotice';
import '@/components/features/agents/composer/StarterTasks';
import '@/components/features/agents/composer/TaskAccount';
import '@/components/features/agents/composer/UserHomeInsights';
import '@/components/features/agents/mcp/McpSubmenu';
import '@/components/features/agents/plugins/PluginSelectionDialog';
import '@/components/features/agents/skills/SkillPicker';
import '@/components/features/agents/ssh/SshSubmenu';
import '@/components/features/agents/SubscriptionMark';
