import { useCallback, useState } from 'react';
import type { InspectorSelection } from '../trajectory/trajectoryInspectorTabs';

/** What has the right-hand region: the workspace and the step inspector take turns there. */
type SidePane =
  | { name: 'workspace'; fullScreen: boolean }
  | { name: 'inspector'; selection: InspectorSelection };

/** The side pane, and how it changes. The functions keep their identity. */
export function useSidePane() {
  const [sidePane, setSidePane] = useState<SidePane | null>(null);
  /** Full screen stays while the open workspace is asked for again, as by choosing a tab. */
  const showWorkspace = useCallback(
    () =>
      setSidePane((current) =>
        current?.name === 'workspace' ? current : { name: 'workspace', fullScreen: false },
      ),
    [],
  );
  const toggleWorkspaceFullScreen = useCallback(
    () =>
      setSidePane((current) =>
        current?.name === 'workspace' ? { ...current, fullScreen: !current.fullScreen } : current,
      ),
    [],
  );
  /** `select` gets what the inspector shows, or null, and may answer null to change nothing. */
  const showInspector = useCallback(
    (select: (shown: InspectorSelection | null) => InspectorSelection | null) =>
      setSidePane((current) => {
        const selection = select(current?.name === 'inspector' ? current.selection : null);
        return selection ? { name: 'inspector', selection } : current;
      }),
    [],
  );
  /** Closes the pane of this name, or, without one, whichever has the region. */
  const closeSidePane = useCallback(
    (name?: SidePane['name']) =>
      setSidePane((current) => (name && current?.name !== name ? current : null)),
    [],
  );
  return {
    workspaceOpen: sidePane?.name === 'workspace',
    workspaceFullScreen: sidePane?.name === 'workspace' && sidePane.fullScreen,
    inspector: sidePane?.name === 'inspector' ? sidePane.selection : null,
    showWorkspace,
    toggleWorkspaceFullScreen,
    showInspector,
    closeSidePane,
  };
}
