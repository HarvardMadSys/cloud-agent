'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { getAgentJobFiles } from '@/lib/api/agents';
import type { AgentJobFileApi, AgentJobFileEntryApi, AgentJobSymlinkApi } from '@/lib/api/agents';
import { filesError, isMissing } from '../readFailures';

/** One directory of the workspace tree, as far as it has been loaded. */
export interface WorkspaceDirectory {
  entries: AgentJobFileEntryApi[] | null;
  /** Set when the listing leaves entries out, so `entries` is not the whole folder. */
  truncated?: true;
  loading: boolean;
  error: string | null;
}

/** A listing's incompleteness, carried only when it is set. */
const partialListing = (truncated: boolean | undefined) =>
  truncated ? { truncated: true as const } : {};

/**
 * A path-keyed record with no prototype, holding the entries of `sources`.
 * Workspace paths are the agent's to choose. On a plain object, a folder named
 * `constructor` or `__proto__` reads back an Object.prototype member: shown
 * open before anyone opened it, with that member standing in for its listing.
 */
const byPath = <T>(...sources: Array<Record<string, T>>): Record<string, T> =>
  Object.assign(Object.create(null) as Record<string, T>, ...sources);

interface WorkspaceFilesState {
  /** Loaded directories keyed by path; the workspace root is the empty string. */
  directories: Record<string, WorkspaceDirectory>;
  expanded: Record<string, boolean>;
  selected: string | null;
  /** A directly opened folder remains browsable even when a parent listing omits it. */
  directoryPath: string | null;
  file: AgentJobFileApi | AgentJobSymlinkApi | null;
  fileLoading: boolean;
  fileError: string | null;
  /** The failed read found nothing at the selected path (404), rather than failing. */
  fileMissing: boolean;
  source: 'workspace' | null;
  toggleDirectory: (path: string) => void;
  retryDirectory: (path: string) => void;
  openFile: (path: string) => void;
  retryFile: () => void;
  showRootDirectory: () => void;
  closeFile: () => void;
  reload: () => void;
}

/**
 * Browse the workspace as a lazily expanded tree, only while the tab is active.
 *
 * Each directory is one request, cached under its path, so expanding a folder
 * never discards the rest of the tree. A refresh (job state change, or a save)
 * refetches the root, every open folder and the open file. Closed folders are
 * marked stale and refetched when they are next opened.
 */
export function useWorkspaceFiles(
  jobId: string,
  enabled: boolean,
  refreshKey = '',
): WorkspaceFilesState {
  const [directories, setDirectories] = useState(() => byPath<WorkspaceDirectory>());
  const [expanded, setExpanded] = useState(() => byPath<boolean>());
  const [selected, setSelected] = useState<string | null>(null);
  const [directoryPath, setDirectoryPath] = useState<string | null>(null);
  const [file, setFile] = useState<AgentJobFileApi | AgentJobSymlinkApi | null>(null);
  const [fileLoading, setFileLoading] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [fileMissing, setFileMissing] = useState(false);
  const [source, setSource] = useState<'workspace' | null>(null);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((value) => value + 1), []);

  // A refresh invalidates every in-flight request: results from an older
  // generation belong to a workspace state the user is no longer looking at.
  const generation = useRef(0);
  const directoryGenerations = useRef(new Map<string, number>());
  const directoryRequests = useRef(new Map<string, { generation: number; request: number }>());
  const directoryRequest = useRef(0);
  const fileRequest = useRef(0);
  const alive = useRef(true);
  const expandedRef = useRef(expanded);
  const selectedRef = useRef(selected);

  useEffect(() => {
    expandedRef.current = expanded;
    selectedRef.current = selected;
  }, [expanded, selected]);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const loadDirectory = useCallback(
    async (path: string) => {
      const mine = generation.current;
      if (directoryRequests.current.get(path)?.generation === mine) return;
      const request = ++directoryRequest.current;
      directoryRequests.current.set(path, { generation: mine, request });
      const isCurrent = () =>
        alive.current &&
        mine === generation.current &&
        directoryRequests.current.get(path)?.request === request;
      setDirectories((current) =>
        byPath(current, {
          [path]: {
            entries: current[path]?.entries ?? null,
            ...partialListing(current[path]?.truncated),
            loading: true,
            error: null,
          },
        }),
      );
      try {
        const node = await getAgentJobFiles(jobId, path);
        if (!isCurrent()) return;
        directoryGenerations.current.set(path, mine);
        setDirectories((current) =>
          byPath(current, {
            [path]: {
              entries: node.kind === 'directory' ? (node.entries ?? []) : [],
              ...partialListing(node.kind === 'directory' && node.truncated),
              loading: false,
              error: null,
            },
          }),
        );
        if (path === '') setSource(node.source ?? null);
      } catch (cause) {
        if (!isCurrent()) return;
        setDirectories((current) =>
          byPath(current, {
            [path]: { entries: null, loading: false, error: filesError(cause) },
          }),
        );
      } finally {
        if (directoryRequests.current.get(path)?.request === request)
          directoryRequests.current.delete(path);
      }
    },
    [jobId],
  );

  const loadFile = useCallback(
    async (path: string) => {
      const mine = generation.current;
      const request = ++fileRequest.current;
      const isCurrent = () =>
        alive.current && mine === generation.current && request === fileRequest.current;
      setFileLoading(true);
      setFileError(null);
      setFileMissing(false);
      try {
        const node = await getAgentJobFiles(jobId, path);
        if (!isCurrent()) return;
        if (node.kind === 'directory') {
          // A typed folder may have parents that the tree has never loaded.
          // Reveal them too, using the path accepted by the workspace API.
          const parts = node.path.split('/').filter(Boolean);
          const ancestors = parts.map((_, index) => parts.slice(0, index + 1).join('/'));
          directoryRequests.current.delete(node.path);
          directoryGenerations.current.set(node.path, mine);
          setDirectories((current) =>
            byPath(current, {
              [node.path]: {
                entries: node.entries ?? [],
                ...partialListing(node.truncated),
                loading: false,
                error: null,
              },
            }),
          );
          setExpanded((current) =>
            byPath(current, Object.fromEntries(ancestors.map((ancestor) => [ancestor, true]))),
          );
          for (const ancestor of ancestors.slice(0, -1)) {
            if (directoryGenerations.current.get(ancestor) !== mine) void loadDirectory(ancestor);
          }
          setSelected(null);
          setDirectoryPath(node.path);
          selectedRef.current = null;
          setFile(null);
          if (node.source) setSource(node.source);
        } else {
          setFile(node);
        }
      } catch (cause) {
        if (!isCurrent()) return;
        setFile(null);
        setFileError(filesError(cause));
        setFileMissing(isMissing(cause));
      } finally {
        if (isCurrent()) setFileLoading(false);
      }
    },
    [jobId, loadDirectory],
  );

  useEffect(() => {
    if (!enabled || !jobId) return;
    generation.current += 1;
    // Deliberately not `setDirectories({})`. `loadDirectory` already keeps the
    // entries it has while it reloads, so clearing here bought nothing except
    // a full blank-and-repaint of the tree on every refresh — and the refresh
    // fires while the agent is writing, which is exactly when the user is
    // watching. A stale row for one round trip beats an empty panel.
    const open = expandedRef.current;
    for (const path of ['', ...Object.keys(open).filter((path) => open[path])]) {
      void loadDirectory(path);
    }
    if (selectedRef.current) void loadFile(selectedRef.current);
  }, [enabled, jobId, refreshKey, tick, loadDirectory, loadFile]);

  const toggleDirectory = useCallback(
    (path: string) => {
      const open = Boolean(expanded[path]);
      setExpanded((current) => byPath(current, { [path]: !open }));
      if (
        !open &&
        (!directories[path]?.entries ||
          directoryGenerations.current.get(path) !== generation.current) &&
        directoryRequests.current.get(path)?.generation !== generation.current
      ) {
        void loadDirectory(path);
      }
    },
    [directories, expanded, loadDirectory],
  );

  const openFile = useCallback(
    (path: string) => {
      selectedRef.current = path;
      setSelected(path);
      setFile(null);
      void loadFile(path);
    },
    [loadFile],
  );

  const closeFile = useCallback(() => {
    fileRequest.current += 1;
    selectedRef.current = null;
    setSelected(null);
    setFile(null);
    setFileLoading(false);
    setFileError(null);
    setFileMissing(false);
  }, []);

  const retryDirectory = useCallback((path: string) => void loadDirectory(path), [loadDirectory]);
  const retryFile = useCallback(() => {
    if (selectedRef.current) void loadFile(selectedRef.current);
  }, [loadFile]);
  const showRootDirectory = useCallback(() => {
    setDirectoryPath(null);
    // A path read can resolve to either a file or a folder. Returning to the
    // root supersedes that navigation, so a late folder must not focus the
    // tree again. Keep an already loaded preview beside the root tree.
    fileRequest.current += 1;
    setFileLoading(false);
    if (!file) {
      selectedRef.current = null;
      setSelected(null);
      setFileError(null);
      setFileMissing(false);
    }
  }, [file]);

  return {
    directories,
    expanded,
    selected,
    directoryPath,
    file,
    fileLoading,
    fileError,
    fileMissing,
    source,
    toggleDirectory,
    retryDirectory,
    openFile,
    retryFile,
    showRootDirectory,
    closeFile,
    reload,
  };
}
