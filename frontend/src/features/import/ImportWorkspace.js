import React, { useState, useRef, useEffect, useMemo, useCallback } from 'react';
import {
  X,
  Play,
  RefreshCw,
  AlertTriangle,
  Network,
  Check,
  Upload,
  RotateCcw,
  Loader2,
} from 'lucide-react';
import OntologyMetadataForm from "../../Components/OntologyMetadataForm";
import OntologyPublicationPanel from "../../Components/OntologyPublicationPanel";
import NativeChangeActions from "../../Components/NativeChangeActions";
import { withApiRequestId } from "../../utils/apiErrorMessage";
import { combineXsdFiles } from "../../Components/xsdFolderBundle";
import XsdDependencies, { appendXsdDependencies } from "../../Components/XsdDependencies";
import { fileSha256 } from "../../utils/fileDigest";
import { API_METHODS, apiClient, dataPipelineAPI, getClientSessionId, setClientSessionId } from "../../services/apiClient";
import { serviceAuthHeaders, getCredentialProfile } from "../../services/serviceAuth";
import { useOntologies } from "../../contexts/OntologyContext";
import { API, buildUrl, buildSemanticServiceUrl, replaceParams } from "../../config";
import {
  backendToFrontendStage,
  buildWorkflowStages,
  getStageLabel,
  getWorkflowDisplayName,
  inferFileTypeFromExtension,
  isImportWorkflow,
  mergeWorkflowRuntimeOptions,
  recommendWorkflowForFile,
  resolveWorkflow,
  supportedFormats,
  workflowCatalog,
  ingestionFamilyIds,
  workflowFamilyId,
  activityWorkspaceLink,
} from "../../workflows/workflowEngine";
import { governedRunStatus, pipelineRunLink } from "../../workflows/runTracking";
import useMountedRef from "../../hooks/useMountedRef";
import useImportTaskTracking from "./hooks/useImportTaskTracking";
import ImportLoadReview from "./ImportLoadReview";
import { stageGovernedChangeSource } from "../../workflows/governedChangeSource";
import { isModelInstanceFile, governedSourceProfile, importJobState, getFileExtensionFromName, getWorkflowNote, isOntologySourceFile, isResumablePersistedJob, isTerminalPipelineStatus, requiresOntologyMetadataCapture, serializeFileForPersistence } from "../../workflows/importPresentation";
import { UI_COLORS as C } from "../../styles/uiTokens";

const IMPORT_JOBS_STORAGE_KEY = 'eif.import.jobs.v2';
const IMPORT_ONTOLOGIES_CACHE_KEY = 'eif.import.ontologies.v1';
const PRIMARY_WORKFLOW_IDS = new Set(ingestionFamilyIds);

export default function ImportWorkspace({initialWorkflow=null, changeId=null, onChangeSubmitted=null}) {
  const intakeChangeId = changeId || new URLSearchParams(window.location.hash.split('?')[1] || '').get('change_id');
  const [files, setFiles] = useState([]);
  const [pipelineStatus, setPipelineStatus] = useState({});
  const [error, setError] = useState(null);
  const [startedFiles, setStartedFiles] = useState(new Set());
  const [selectedStage, setSelectedStage] = useState('upload');
  const [previewsByTask, setPreviewsByTask] = useState({});
  const [confirmingImport, setConfirmingImport] = useState(null);
  const previewData = confirmingImport ? previewsByTask[confirmingImport] : null;
  const [preCheck, setPreCheck] = useState(null); // { loading, ready, checks, reason }
  const ingestionWriteToken = '';
  const [publicationPanels, setPublicationPanels] = useState({});
  const [xsdDependencies, setXsdDependencies] = useState([]);
  const [xsdDependencyPaths, setXsdDependencyPaths] = useState('');
  const [dependencyTarget, setDependencyTarget] = useState(null);
  const fileInputRef = useRef(null);
  const [selectedWorkflow, setSelectedWorkflow] = useState(initialWorkflow||'instance.import');
  const [ontologySourceFormat,setOntologySourceFormat]=useState('auto');
  const [instanceSourceProfile,setInstanceSourceProfile]=useState('auto');
  const isOntologyInput=name=>(isOntologySourceFile(name)&&!isModelInstanceFile(name,selectedWorkflow,instanceSourceProfile))||(selectedWorkflow==='ontology.create'&&ontologySourceFormat==='xmi'&&name.toLowerCase().endsWith('.xml'));
  useEffect(()=>{if(initialWorkflow)setSelectedWorkflow(initialWorkflow);},[initialWorkflow]);
  const [ontologyUploadLimits, setOntologyUploadLimits] = useState({ max_file_bytes: 25 * 1024 * 1024, max_schema_set_bytes: 25 * 1024 * 1024 });
  const [workflowOptions, setWorkflowOptions] = useState(workflowCatalog);
  const workflowLoading = false;

  function normalizeOntologyOptions(ontologyList = []) {
    const allOntologies = ontologyList.map(ont => ({
      id: ont.ontology_id || ont.id || ont.value || ont.prefix,
      value: ont.value || ont.ontology_id || ont.id || ont.prefix || ont.name,
      name: ont.label || ont.ontology_name || ont.name,
      file: ont.raw?.original_filename || ont.raw?.stored_filename || ont.name,
      prefix: ont.prefix || ont.ontology_prefix || '',
      uploaded_at: ont.raw?.uploaded_at || ont.raw?.uploadedAt || '',
      source: ont.source,
      usage_count: ont.raw?.usageCount || ont.raw?.usage_count || 0,
      last_used: ont.raw?.lastUsed || ont.raw?.last_used || '',
    }));
    const byOptionKey = new Map();
    allOntologies.forEach((o) => {
      const optionKey = `${o.value || o.id || 'unknown'}:${o.prefix || 'no-prefix'}:${o.file || 'no-file'}`;
      if (!byOptionKey.has(optionKey) || o.uploaded_at > (byOptionKey.get(optionKey).uploaded_at || '')) {
        byOptionKey.set(optionKey, {
          ...o,
          optionKey,
          optionValue: o.value || o.id || `${o.prefix}:${o.file}`,
        });
      }
    });
    return Array.from(byOptionKey.values());
  }

  const [availableOntologies, setAvailableOntologies] = useState(() => {
    try {
      const cached = JSON.parse(window.localStorage.getItem(IMPORT_ONTOLOGIES_CACHE_KEY) || '[]');
      return normalizeOntologyOptions(cached);
    } catch (_err) {
      return [];
    }
  });
  const [mappingFileTypeContext, setMappingFileTypeContext] = useState('');

  // Ontology metadata form for XSD/XMI files
  const [showMetadataForm, setShowMetadataForm] = useState(false);
  const [pendingFileForMetadata, setPendingFileForMetadata] = useState(null);
  const [pendingMetadataFileId, setPendingMetadataFileId] = useState('');
  const [pendingMetadataQueue, setPendingMetadataQueue] = useState([]);
  const [isMetadataLoading, setIsMetadataLoading] = useState(false);
  const [metadataFormPrefill, setMetadataFormPrefill] = useState(null);
  const didRestoreJobsRef = useRef(false);
  const resumedPersistedJobsRef = useRef(false);
  const ontologyLoadAbortRef = useRef(null);
  const importRequestControllersRef = useRef(new Set());
  const ontologyRegistrationsRef = useRef(new Set());
  const xsdFolderBundlesRef = useRef(new WeakMap());
  const fileDigestsRef = useRef(new WeakMap());
  const fileSelectionGeneration = useRef(0);
  const isMountedRef = useMountedRef();
  const { pollPipelineProgress, clearPoller } = useImportTaskTracking({ isMountedRef, setPipelineStatus, setPreviewsByTask });
  const [ontologyCatalogState, setOntologyCatalogState] = useState({
    loading: availableOntologies.length === 0,
    stale: false,
    message: '',
    source: availableOntologies.length > 0 ? 'cache' : 'none',
    lastLoadedAt: null,
  });

  // Get ontologies from centralized context (shared across all components)
  const { ontologies: contextOntologies } = useOntologies();

  useEffect(() => () => {
    ontologyLoadAbortRef.current?.abort();
    importRequestControllersRef.current.forEach((controller) => controller.abort());
    importRequestControllersRef.current.clear();
  }, []);

  const loadOntologyOptions = useCallback(async ({ forceLive = false } = {}) => {
    ontologyLoadAbortRef.current?.abort();
    const controller = new AbortController();
    ontologyLoadAbortRef.current = controller;
    const cachedRaw = window.localStorage.getItem(IMPORT_ONTOLOGIES_CACHE_KEY);
    const cachedOntologies = (() => {
      try {
        return normalizeOntologyOptions(cachedRaw ? JSON.parse(cachedRaw) : []);
      } catch (_err) {
        return [];
      }
    })();

    if (!isMountedRef.current) return;
    setOntologyCatalogState((prev) => ({ ...prev, loading: true, message: forceLive ? 'Refreshing ontology catalog...' : prev.message }));

    try {
      let sourceOntologies = !forceLive ? contextOntologies : [];
      if (!sourceOntologies?.length) {
        let lastErr = null;
        for (let attempt = 0; attempt < 3; attempt += 1) {
          try {
            const response = await API_METHODS.ontology.listRegistered({ signal: controller.signal });
            sourceOntologies = response?.data?.ontologies || [];
            lastErr = null;
            break;
          } catch (err) {
            lastErr = err;
            await new Promise((resolve) => setTimeout(resolve, 700 * (attempt + 1)));
            if (controller.signal.aborted) return;
          }
        }
        if (lastErr) throw lastErr;
      }
      if (controller.signal.aborted || !isMountedRef.current) return;
      const normalized = normalizeOntologyOptions(sourceOntologies);
      if (normalized.length > 0) {
        setAvailableOntologies(normalized);
        window.localStorage.setItem(IMPORT_ONTOLOGIES_CACHE_KEY, JSON.stringify(normalized));
        setOntologyCatalogState({
          loading: false,
          stale: false,
          message: '',
          source: 'live',
          lastLoadedAt: new Date().toISOString(),
        });
      } else {
        setAvailableOntologies([]);
        window.localStorage.removeItem(IMPORT_ONTOLOGIES_CACHE_KEY);
        setOntologyCatalogState({
          loading: false,
          stale: false,
          message: 'No ontologies are registered.',
          source: 'none',
          lastLoadedAt: null,
        });
      }
    } catch (err) {
      if (controller.signal.aborted || !isMountedRef.current) return;
      console.error('Failed to process ontologies:', err);
      if (cachedOntologies.length > 0) {
        setAvailableOntologies(cachedOntologies);
        setOntologyCatalogState({
          loading: false,
          stale: true,
          message: 'Using cached ontology catalog because the live registry is temporarily unavailable.',
          source: 'cache',
          lastLoadedAt: new Date().toISOString(),
        });
        return;
      }
      setOntologyCatalogState({
        loading: false,
        stale: false,
        message: 'Ontology catalog is temporarily unavailable. Retry in a moment.',
        source: 'none',
        lastLoadedAt: null,
      });
    }
    finally {
      if (ontologyLoadAbortRef.current === controller) ontologyLoadAbortRef.current = null;
    }
  }, [contextOntologies, isMountedRef]);

  // Transform context ontologies into DataImportPipeline format
  useEffect(() => {
    loadOntologyOptions();
  }, [loadOntologyOptions]);

  useEffect(() => {
    const invalidate=()=>{
      fileSelectionGeneration.current+=1;
      ontologyLoadAbortRef.current?.abort();
      importRequestControllersRef.current.forEach(controller=>controller.abort());
      setAvailableOntologies([]);
      setPreviewsByTask({}); setConfirmingImport(null);
      window.localStorage.removeItem(IMPORT_ONTOLOGIES_CACHE_KEY);
      setOntologyCatalogState({loading:false,stale:true,source:'none',message:'Reconnect access to refresh ontology choices.',lastLoadedAt:null});
    };
    const refresh=()=>{resumedPersistedJobsRef.current=false;setStartedFiles(previous=>new Set(previous));loadOntologyOptions({forceLive:true});};
    const events=['eif:credentials-changed','eif:credentials-cleared','eif:session-replaced','eif:session-expired'];
    events.forEach(event=>window.addEventListener(event,invalidate));
    window.addEventListener('eif:access-verified',refresh);
    return()=>{events.forEach(event=>window.removeEventListener(event,invalidate));window.removeEventListener('eif:access-verified',refresh);};
  },[loadOntologyOptions]);

  useEffect(() => {
    const loadWorkflowOptions = async () => {
      try {
        const response = await API_METHODS.workflow.getOptions();
        const runtimeOptions = response?.data?.workflows || [];
        setWorkflowOptions(mergeWorkflowRuntimeOptions(workflowCatalog, runtimeOptions));
      } catch (_err) {
        setWorkflowOptions(workflowCatalog);
      }
    };

    loadWorkflowOptions();
  }, []);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(IMPORT_JOBS_STORAGE_KEY);
      if (!raw) {
        didRestoreJobsRef.current = true;
        return;
      }
      const saved = JSON.parse(raw);
      if (Array.isArray(saved.files) && saved.files.length) {
        setFiles(saved.files);
      }
      if (saved.pipelineStatus && typeof saved.pipelineStatus === 'object') {
        setPipelineStatus(saved.pipelineStatus);
      }
      if (Array.isArray(saved.startedFiles) && saved.startedFiles.length) {
        setStartedFiles(new Set(saved.startedFiles));
      }
    } catch (restoreErr) {
      console.warn('[import-jobs] restore failed:', restoreErr);
    } finally {
      didRestoreJobsRef.current = true;
    }
  }, []);

  useEffect(() => {
    if (!didRestoreJobsRef.current) return;
    try {
      const payload = {
        savedAt: new Date().toISOString(),
        files: files.map(serializeFileForPersistence).filter(Boolean),
        pipelineStatus,
        startedFiles: Array.from(startedFiles),
      };
      window.localStorage.setItem(IMPORT_JOBS_STORAGE_KEY, JSON.stringify(payload));
    } catch (persistErr) {
      console.warn('[import-jobs] persist failed:', persistErr);
    }
  }, [files, pipelineStatus, startedFiles]);

  useEffect(() => {
    const resetProjection = () => {
      fileSelectionGeneration.current += 1;
      ontologyLoadAbortRef.current?.abort();
      importRequestControllersRef.current.forEach(controller => controller.abort());
      setXsdDependencies([]);
      setXsdDependencyPaths('');
      setDependencyTarget(null);
      window.localStorage.removeItem(IMPORT_ONTOLOGIES_CACHE_KEY);
      window.localStorage.removeItem(IMPORT_JOBS_STORAGE_KEY);
      setAvailableOntologies([]);
      setFiles([]);
      setPipelineStatus({});
      setStartedFiles(new Set());
      loadOntologyOptions({ forceLive: true });
    };
    window.addEventListener('dt-schema-cleaned', resetProjection);
    const storageReset = event => {
      if (event.key === IMPORT_JOBS_STORAGE_KEY && event.newValue === null) resetProjection();
    };
    window.addEventListener('storage', storageReset);
    return () => {
      window.removeEventListener('dt-schema-cleaned', resetProjection);
      window.removeEventListener('storage', storageReset);
    };
  }, [loadOntologyOptions]);

  useEffect(() => {
    const pending = files.find(f => !startedFiles.has(f.fileId));
    const contextFile = pending || pendingFileForMetadata || files[0];
    const fileTypeContext = contextFile ? inferFileTypeFromExtension(contextFile.name) : '';
    setMappingFileTypeContext(fileTypeContext);
  }, [files, startedFiles, pendingFileForMetadata]);

  useEffect(() => {
    fileSelectionGeneration.current += 1;
    return () => { fileSelectionGeneration.current += 1; };
  }, [selectedWorkflow]);

  useEffect(() => {
    const controller = new AbortController();
    apiClient.get(buildSemanticServiceUrl('ingestion', '/api/v1/ontology-upload-options'), { signal: controller.signal })
      .then(response => {
        const limits = response?.data;
        if (!controller.signal.aborted && Number.isSafeInteger(limits?.max_file_bytes) && limits.max_file_bytes > 0
          && Number.isSafeInteger(limits?.max_schema_set_bytes) && limits.max_schema_set_bytes > 0) setOntologyUploadLimits(limits);
      }).catch(() => {});
    return () => controller.abort();
  }, []);

  const handleFileInput = async (e) => {
    const selectionGeneration = ++fileSelectionGeneration.current;
    const selected = Array.from(e.target.files || []);
    e.target.value = '';
    if (!selected.length) return;
    const oversized = selected.find(file => isOntologyInput(file.name) && file.size > ontologyUploadLimits.max_file_bytes);
    if (oversized) { setError(`Ontology file exceeds ${ontologyUploadLimits.max_file_bytes} bytes: ${oversized.name}`); return; }
    if (selected.every(file => file.name.toLowerCase().endsWith('.xsd')) && selected.reduce((total, file) => total + file.size, 0) > ontologyUploadLimits.max_schema_set_bytes) {
      setError(`Schema set exceeds ${ontologyUploadLimits.max_schema_set_bytes} bytes`); return;
    }
    try {
      for (const source of selected) fileDigestsRef.current.set(source, await fileSha256(source));
      if (!isMountedRef.current || selectionGeneration !== fileSelectionGeneration.current) return;
    } catch (failure) { setError(failure.message); return; }
    await handleFiles(selected);
  };

  const queueOntologyRegistration = (selectedOntologyFiles) => {
    const queuedFiles = selectedOntologyFiles.map(file => ({
      fileId: file.name + '_' + Math.random().toString(36).substr(2, 9),
      name: file.name,
      size: file.size,
      fileObj: file,
      sourceDigest: fileDigestsRef.current.get(file),
      schemaSetSources: (xsdFolderBundlesRef.current.get(file)?.sources || []).map(source => source.name),
      workflowId: 'ontology.create',
      sourceFormat:ontologySourceFormat==='xmi'&&file.name.toLowerCase().endsWith('.xml')?'xmi':undefined,
      createdAt: new Date().toLocaleTimeString(),
      pendingMetadata: true,
      description: '',
      generationType: '',
      schemaType: 'schema',
      prefix: '',
      ontologyName: '',
    }));

    setFiles(prev => [...prev, ...queuedFiles]);
    setPipelineStatus(prev => {
      const next = { ...prev };
      queuedFiles.forEach((file) => {
        next[file.fileId] = {
          stage: 'upload',
          backendStage: 'upload',
          progress: 0,
          status: 'pending',
          message: requiresOntologyMetadataCapture(file.name)
            ? 'Add ontology details to continue'
            : 'Ready for ontology registration',
          error: false,
        };
      });
      return next;
    });
    setPendingMetadataQueue(prev => [...prev, ...queuedFiles.map(file => file.fileId)]);
    setError(null);
  };

  const queueInstanceImports = (selectedInstanceFiles, workflowId = 'instance.import') => {
    const filesWithIds = selectedInstanceFiles.map(file => ({
      fileId: file.name + '_' + Math.random().toString(36).substr(2, 9),
      name: file.name,
      size: file.size,
      fileObj: file,
      sourceDigest: fileDigestsRef.current.get(file),
      workflowId,
      sourceProfile: instanceSourceProfile,
      createdAt: new Date().toLocaleTimeString()
    }));

    setFiles(prev => [...prev, ...filesWithIds]);
    setError(null);
  };

  const handleFiles = async (fileList) => {
    const selectionGeneration = fileSelectionGeneration.current;
    let selected = Array.from(fileList);
    if (selected.length > 1 && selected.every(file => file.name.toLowerCase().endsWith('.xsd'))) {
      try {
        // Resolve supplied dependencies before queuing an upload. Keep the
        // original selection for recovery when companion files are missing.
        let bundle;
        try { bundle = await combineXsdFiles(selected, selected, true); }
        catch (failure) {
          if (!/Missing companion|Select exactly one local companion|Schema dependency escapes/.test(failure.message)) throw failure;
          bundle = await combineXsdFiles(selected);
        }
        if (!isMountedRef.current || selectionGeneration !== fileSelectionGeneration.current) return;
        fileDigestsRef.current.set(bundle.root, await fileSha256(bundle.root));
        if (!isMountedRef.current || selectionGeneration !== fileSelectionGeneration.current) return;
        xsdFolderBundlesRef.current.set(bundle.root, bundle);
        selected = [bundle.root];
      } catch (failure) { if (isMountedRef.current && selectionGeneration === fileSelectionGeneration.current) setError(failure.message); return; }
    }
    const newFiles = selected.filter(file => {
      const ext = getFileExtensionFromName(file.name);
      return supportedFormats.some(f => f.ext === ext);
    });

    if (newFiles.length === 0) {
      setError('No supported files. Accepted: ' + supportedFormats.map(f => f.ext).join(', '));
      return;
    }

    const MAX_SIZE = 500 * 1024 * 1024;
    const oversized = newFiles.filter(f => f.size > (isOntologyInput(f.name) ? ontologyUploadLimits.max_file_bytes : MAX_SIZE));
    if (oversized.length > 0) {
      setError(`File exceeds the supported upload limit: ${oversized.map(f => f.name).join(', ')}`);
      return;
    }

    const ontologyFiles = newFiles.filter((file) => isOntologyInput(file.name));
    const documentFiles = newFiles.filter((file) => inferFileTypeFromExtension(file.name) === 'document');
    const isArchimateWorkflowFile = (file) => (
      inferFileTypeFromExtension(file.name) === 'archimate'
      || (selectedWorkflow === 'architecture.archimate' && getFileExtensionFromName(file.name) === '.xml')
    );
    const archimateFiles = newFiles.filter(isArchimateWorkflowFile);
    const instanceFiles = newFiles.filter((file) => (
      !isOntologyInput(file.name)
      && !isArchimateWorkflowFile(file)
      && inferFileTypeFromExtension(file.name) !== 'document'
    ));

    const routeToOntologyWorkflow = selectedWorkflow === 'instance.import' && ontologyFiles.length > 0 && instanceFiles.length === 0 && archimateFiles.length === 0 && documentFiles.length === 0;
    const routeToArchitectureWorkflow = selectedWorkflow === 'instance.import' && archimateFiles.length > 0 && instanceFiles.length === 0 && ontologyFiles.length === 0 && documentFiles.length === 0;
    const routeToDocumentWorkflow = selectedWorkflow === 'instance.import' && documentFiles.length > 0 && instanceFiles.length === 0 && ontologyFiles.length === 0 && archimateFiles.length === 0;
    const routeToInstanceWorkflow = ['ontology.create', 'architecture.archimate', 'document.unstructured'].includes(selectedWorkflow) && instanceFiles.length > 0 && ontologyFiles.length === 0 && archimateFiles.length === 0 && documentFiles.length === 0;
    const effectiveWorkflow = routeToOntologyWorkflow
      ? 'ontology.create'
      : routeToArchitectureWorkflow
        ? 'architecture.archimate'
        : routeToDocumentWorkflow
          ? 'document.unstructured'
          : routeToInstanceWorkflow
            ? 'instance.import'
            : selectedWorkflow;

    if (effectiveWorkflow !== selectedWorkflow) {
      setSelectedWorkflow(effectiveWorkflow);
    }

    if (effectiveWorkflow === 'ontology.create') {
      const wrongFiles = [...instanceFiles, ...archimateFiles, ...documentFiles];
      if (wrongFiles.length > 0) {
        setError(`Create ontology only accepts ontology or schema sources. Move these files to the appropriate import workflow: ${wrongFiles.map((file) => file.name).join(', ')}`);
        return;
      }

      if (ontologyFiles.length === 0) {
        setError('Select an ontology or schema file to continue.');
        return;
      }

      queueOntologyRegistration(ontologyFiles);
      return;
    }

    if (effectiveWorkflow === 'architecture.archimate') {
      if (ontologyFiles.length > 0 || instanceFiles.length > 0 || documentFiles.length > 0) {
        setError(`Import ArchiMate process model only accepts ArchiMate Model Exchange files. Remove: ${[...ontologyFiles, ...instanceFiles, ...documentFiles].map((file) => file.name).join(', ')}`);
        return;
      }
      if (archimateFiles.length === 0) {
        setError('Select an ArchiMate Model Exchange file to continue.');
        return;
      }
      queueInstanceImports(archimateFiles, 'architecture.archimate');
      return;
    }

    if (effectiveWorkflow === 'document.unstructured') {
      if (ontologyFiles.length > 0 || instanceFiles.length > 0 || archimateFiles.length > 0) {
        setError(`Document processing workflow only accepts PDF, Word, PowerPoint, Text, Markdown, or HTML files. Remove: ${[...ontologyFiles, ...instanceFiles, ...archimateFiles].map((file) => file.name).join(', ')}`);
        return;
      }
      if (documentFiles.length === 0) {
        setError('Select a PDF, Word, PowerPoint, Text, Markdown, or HTML file to continue.');
        return;
      }
      queueInstanceImports(documentFiles, 'document.unstructured');
      return;
    }

    if (effectiveWorkflow === 'instance.import' && (ontologyFiles.length > 0 || archimateFiles.length > 0 || documentFiles.length > 0)) {
      const wrongFiles = [...ontologyFiles, ...archimateFiles, ...documentFiles];
      setError(`Import instance graph only accepts structured source data files. Move these files to the appropriate workflow: ${wrongFiles.map((file) => file.name).join(', ')}`);
      return;
    }

    queueInstanceImports(instanceFiles, 'instance.import');
  };

  // Handle metadata form submission for ontology files
  const handleMetadataSubmit = async (metadata) => {
    if (!pendingFileForMetadata) return;

    setIsMetadataLoading(true);

    try {
      const fileId = pendingMetadataFileId || pendingFileForMetadata.name + '_' + Math.random().toString(36).substr(2, 9);

      setFiles(prev => prev.map(f => (
        f.fileId === fileId
          ? {
              ...f,
              ontologyName: metadata.ontologyName,
              prefix: metadata.prefix,
              generationType: metadata.generationType,
              description: metadata.description || '',
              schemaType: metadata.schemaType || 'schema',
              fileType: metadata.fileType,
              pendingMetadata: false,
            }
          : f
      )));
      setPipelineStatus(prev => ({
        ...prev,
        [fileId]: {
          ...(prev[fileId] || {}),
          stage: 'upload',
          backendStage: 'upload',
          progress: 0,
          status: 'pending',
          message: `Metadata saved for '${metadata.ontologyName}'. Click Start to register ontology.`,
          error: false,
        }
      }));
      setPendingMetadataQueue(prev => prev.filter(id => id !== fileId));
      setMetadataFormPrefill(null);
      setShowMetadataForm(false);
      setPendingFileForMetadata(null);
      setPendingMetadataFileId('');
      setError(null);
    } finally {
      setIsMetadataLoading(false);
    }
  };

  const startOntologyRegistration = async (file) => {
    if (!file.fileObj) {
      setError('Re-attach the source file to retry this restored job.');
      return;
    }
    if (!(ingestionWriteToken.trim() || getCredentialProfile('INGESTION_WRITE_TOKEN'))) {
      setError('Upload access is not connected. Reconnect in Admin / Service credentials with governed write access enabled. If INGESTION_WRITE_TOKEN is not granted, the administrator must check its central credential profile.');
      return;
    }
    const fileId = file.fileId;
    if (ontologyRegistrationsRef.current.has(fileId)) return;
    if (file.pendingMetadata || !file.ontologyName || !file.generationType) {
      setMetadataFormPrefill({
        ontologyName: file.ontologyName || '',
        prefix: file.prefix || '',
        description: file.description || '',
        generationType: file.generationType || '',
        schemaType: file.schemaType || 'schema',
      });
      setPendingFileForMetadata(file.fileObj);
      setPendingMetadataFileId(fileId);
      setShowMetadataForm(true);
      setError(`Complete ontology details for ${file.name} before starting.`);
      return;
    }

    const folderBundle = xsdFolderBundlesRef.current.get(file.fileObj);
    const selectedDependencies = folderBundle?.files || [];
    const hasXsdDependencies = file.fileType === 'xsd' && selectedDependencies.length > 0;
    const controller = new AbortController();
    ontologyRegistrationsRef.current.add(fileId);
    importRequestControllersRef.current.add(controller);
    try {
      setStartedFiles(prev => new Set([...prev, fileId]));
      setPipelineStatus(prev => ({
        ...prev,
        [fileId]: {
          ...(prev[fileId] || {}),
          stage: 'upload',
          backendStage: 'upload',
          progress: 15,
          status: 'processing',
          message: 'Preparing source...',
          startedAt: new Date().toISOString(),
          error: false,
        }
      }));

      const options = {
        headers: { Authorization: `Bearer ${getCredentialProfile('INGESTION_WRITE_TOKEN')}` },
        timeout: getImportTimeoutMs(), signal: controller.signal,
      };
      let change = pipelineStatus[fileId]?.importChange;
      if (!change) {
        const draft = new FormData();
        draft.append('filename', (folderBundle?.root || file.fileObj).name);
        const { data } = await apiClient.post(buildSemanticServiceUrl('ingestion', '/api/v1/import/changes'), draft, options);
        change = data;
        if (!change?.task_id) throw new Error('Could not start the ontology change.');
      }
      setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], importChange: change } }));
      const taskId = change.task_id;
      if (!change.staged) {
        const form = new FormData();
        form.append('change_id', taskId);
        form.append('file', folderBundle?.root || file.fileObj);
        if (hasXsdDependencies) appendXsdDependencies(form, folderBundle?.root || file.fileObj, selectedDependencies, folderBundle.paths);
        form.append('ontology_name', file.ontologyName);
        form.append('generation_type', file.generationType);
        form.append('schema_type', file.schemaType || 'schema');
        form.append('prefix', file.prefix || '');
        form.append('description', file.description || '');
        const { data } = await apiClient.post(buildSemanticServiceUrl('ingestion', '/api/v1/engineering-workflows'), form, options);
        if (data?.task_id !== taskId || data.status !== 'staged') throw new Error('Could not confirm the retained schema set.');
        change = { ...change, staged: true, schema: true, request_number: data.request_number || change.request_number };
        setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], importChange: change } }));
      }
      const { data } = await apiClient.post(
        buildSemanticServiceUrl('ingestion', `/api/v1/import/${encodeURIComponent(taskId)}/change/submit`), {}, options,
      );
      if (data?.task_id !== taskId || !data.change_request) throw new Error('Could not confirm the submitted change.');
      setPipelineStatus(prev => ({
        ...prev, [fileId]: { ...prev[fileId], importChange: { ...change, submitted: true },
          stage: 'validate', status: 'awaiting_review', progress: 100, message: 'Awaiting CR review' },
      }));
      setStartedFiles(prev => { const next = new Set(prev); next.delete(fileId); return next; });
    } catch (err) {
      if (controller.signal.aborted) return;
      const backendDetail = err?.response?.data?.detail;
      const detail = withApiRequestId(Array.isArray(backendDetail)
        ? backendDetail.map(item => `${Array.isArray(item.loc) ? item.loc.join('.') : 'Upload'}: ${item.msg || 'Invalid value'}`).join('; ')
        : typeof backendDetail === 'string' ? backendDetail
          : backendDetail && typeof backendDetail === 'object'
            ? `${backendDetail.stage ? `Stage ${backendDetail.stage}: ` : ''}${backendDetail.message || backendDetail.code || err.message}${backendDetail.failure_kind ? ` (${backendDetail.failure_kind})` : ''}`
            : err.message, err);
      setPipelineStatus(prev => ({
        ...prev,
        [fileId]: {
          ...(prev[fileId] || {}),
          stage: 'error',
          backendStage: 'error',
          progress: 0,
          status: 'failed',
          message: String(detail),
          error: true,
        }
      }));
      setStartedFiles(prev => {
        const next = new Set(prev);
        next.delete(fileId);
        return next;
      });
      if (file.fileType === 'xsd' && /schema dependency|schemaLocation|companion/i.test(String(detail))) {
        setXsdDependencies(folderBundle?.files || []); setXsdDependencyPaths(folderBundle?.paths || '');
        setDependencyTarget(file);
      }
      setError(`Error uploading ontology: ${detail}`);
    } finally {
      ontologyRegistrationsRef.current.delete(fileId);
      importRequestControllersRef.current.delete(controller);
    }
  };

  // Map file extension to ontology id (dynamic, not hardcoded)
  const getOntologyForFile = (fileName) => {
    const fileType = inferFileTypeFromExtension(fileName);

    if (fileType === 'step') return 'step_ap242_mbd3d';
    if (fileType === 'ontology') return '';
    if (fileType === 'json' || fileType === 'xml') return '';

    return '';
  };

  const getAlignmentPolicy = (fileName) => {
    const fileType = inferFileTypeFromExtension(fileName);
    const isStep = fileType === 'step';
    const isDirectOntology = fileType === 'ontology';

    return {
      fileType,
      isStep,
      isDirectOntology,
      forcedMapping: isStep ? 'step_ap242_mbd3d' : '',
    };
  };

  const startDocumentPipeline = async file => {
    const token = getCredentialProfile('INGESTION_WRITE_TOKEN');
    if (!token) { setError('Connect ingestion write access in Admin.'); return; }
    const fileId = file.fileId;
    if (ontologyRegistrationsRef.current.has(fileId)) return;
    const controller = new AbortController();
    ontologyRegistrationsRef.current.add(fileId);
    importRequestControllersRef.current.add(controller);
    const options = {
      headers: { Authorization: `Bearer ${token}` }, timeout: getImportTimeoutMs(), signal: controller.signal,
    };
    try {
      setStartedFiles(prev => new Set([...prev, fileId]));
      setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], stage: 'upload', status: 'processing',
        progress: 0, error: false, message: 'Preparing document' } }));
      let change = pipelineStatus[fileId]?.importChange;
      if (!change) {
        const draft = new FormData();
        draft.append('filename', file.fileObj.name);
        const { data } = await apiClient.post(buildSemanticServiceUrl('ingestion', '/api/v1/import/changes'), draft, options);
        change = data;
        if (!change?.task_id) throw new Error('Could not start the document change.');
        setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], importChange: change } }));
      }
      if (!change.staged) {
        const source = new FormData();
        source.append('files', file.fileObj);
        source.append('change_id', change.task_id);
        const { data } = await apiClient.post(buildSemanticServiceUrl('ingestion', '/api/v1/documents/jobs'), source, options);
        if (data?.task_id !== change.task_id || data.status !== 'staged') throw new Error('Could not confirm the staged document.');
        change = { ...change, staged: true, document: true, request_number: data.request_number || change.request_number };
        setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], importChange: change } }));
      }
      const { data } = await apiClient.post(
        buildSemanticServiceUrl('ingestion', `/api/v1/import/${encodeURIComponent(change.task_id)}/change/submit`), {}, options,
      );
      if (data?.task_id !== change.task_id || !data.change_request) throw new Error('Could not confirm the submitted change.');
      setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], importChange: { ...change, submitted: true },
        stage: 'validate', status: 'awaiting_review', progress: 100, message: 'Awaiting CR review' } }));
      setError(null);
    } catch (error) {
      if (controller.signal.aborted) return;
      const detail = error?.response?.data?.detail;
      const message = typeof detail === 'string' ? detail : error.message;
      setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], stage: 'error', status: 'failed', message, error: true } }));
      setError(message);
    } finally {
      setStartedFiles(prev => { const next = new Set(prev); next.delete(fileId); return next; });
      ontologyRegistrationsRef.current.delete(fileId);
      importRequestControllersRef.current.delete(controller);
    }
  };

  const startImport = async (file) => {
    const workflow = workflowOptions.find(w => w.id === (file.workflowId || selectedWorkflow)) || resolveWorkflow(file.workflowId || selectedWorkflow);
    if (workflow?.status !== 'available') {
      setError(`${getWorkflowDisplayName(file.workflowId || selectedWorkflow)} is not connected to backend services yet. Review the workflow plan, then choose an available workflow to run.`);
      return;
    }

    const fileId = file.fileId;
    const governedProfile = workflow?.id === 'instance.import' ? governedSourceProfile(file.name, file.sourceProfile) : null;
    if (intakeChangeId && workflow?.id !== 'instance.import') {
      setError('This change accepts one instance source file.');
      return;
    }
    const uploadToken = getCredentialProfile('INGESTION_WRITE_TOKEN');
    if (!uploadToken) {
      setError('Connect ingestion write access in Admin before starting.');
      return;
    }

    try {
      const formData = new FormData();
      formData.append('file', file.fileObj);
      const requestOptions = {
        headers: { Authorization: `Bearer ${uploadToken}` },
        timeout: getImportTimeoutMs(),
      };
      let change = pipelineStatus[fileId]?.importChange;
      if (intakeChangeId && change?.task_id !== intakeChangeId) change = { task_id: intakeChangeId };
      setStartedFiles(prev => new Set([...prev, fileId]));
      setPipelineStatus(prev => ({
        ...prev, [fileId]: { ...prev[fileId], stage: 'upload', progress: 0, error: false, message: 'Preparing source...' },
      }));
      if (!change) {
        const changeForm = new FormData();
        changeForm.append('filename', file.fileObj.name);
        const response = await apiClient.post(
          buildSemanticServiceUrl('ingestion', '/api/v1/import/changes'), changeForm, requestOptions,
        );
        change = response.data;
        if (!change?.task_id) throw new Error('Could not start the import Change Request.');
      }
      setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], importChange: change } }));

      if (governedProfile) {
        const taskId = change.task_id;
        if (!change.staged) {
          const staged = await stageGovernedChangeSource(taskId, formData, governedProfile, requestOptions);
          change = { ...change, request_number: staged.request_number, staged: true };
          setPipelineStatus(prev => ({ ...prev, [fileId]: { ...prev[fileId], importChange: change } }));
        }
        const { data: submitted } = await apiClient.post(
          buildSemanticServiceUrl('ingestion', `/api/v1/import/${encodeURIComponent(taskId)}/change/submit`), {}, requestOptions,
        );
        if (submitted?.task_id !== taskId || submitted.change_request?.state !== 'submitted') {
          throw new Error('Check the retained request in Change Control.');
        }
        setPipelineStatus(prev => ({
          ...prev, [fileId]: { ...prev[fileId], importChange: { ...change, governed: true, submitted: true },
            stage: 'validate', status: 'awaiting_review', progress: 100, message: 'Awaiting CR review' },
        }));
        onChangeSubmitted?.();
        setStartedFiles(prev => { const next = new Set(prev); next.delete(fileId); return next; });
        return;
      }

      const policy = getAlignmentPolicy(file.name);
      const ontologyToUse = policy.isStep ? policy.forcedMapping : getOntologyForFile(file.name);
      if (ontologyToUse) formData.append('ontology_id', ontologyToUse);
      formData.append('change_id', change.task_id);
      if (file.sourceProfile === 'records' && /\.(json|xml)$/i.test(file.name)) formData.append('source_mapping', 'detect');

      const uploadData = await apiClient.post(API.import.upload, formData, {
        headers: { Authorization: `Bearer ${uploadToken}` },
        timeout: getImportTimeoutMs(),
      });
      const taskId = (uploadData.data || uploadData).task_id;

      if (!taskId) {
        throw new Error('Server did not return a task ID. Upload may have failed.');
      }

      setPipelineStatus(prev => ({
        ...prev,
        [fileId]: {
          ...prev[fileId],
          taskId,
          stage: 'convert',
          progress: 10,
          message: policy.isStep ? `Converting with AP242 context: ${ontologyToUse}` : 'Converting file...'
        }
      }));

      // Give backend a brief moment to initialize task state before first poll.
      await new Promise(resolve => setTimeout(resolve, 300));
      await pollPipelineProgress(taskId, fileId);
    } catch (err) {
      const detail = err?.response?.data?.detail || err?.response?.data?.error || err.message;
      setPipelineStatus(prev => ({
        ...prev,
        [fileId]: {
          ...prev[fileId],
          stage: 'error',
          message: String(detail),
          error: true
        }
      }));
      setStartedFiles(prev => {
        const next = new Set(prev);
        next.delete(fileId);
        return next;
      });
    }
  };

  useEffect(() => {
    if (showMetadataForm || isMetadataLoading) return;
    if (!pendingMetadataQueue.length) return;

    const nextFileId = pendingMetadataQueue[0];
    const nextFile = files.find(f => f.fileId === nextFileId);
    if (!nextFile) {
      setPendingMetadataQueue(prev => prev.filter(id => id !== nextFileId));
      return;
    }

    setMetadataFormPrefill({
      ontologyName: nextFile.ontologyName || '',
      prefix: nextFile.prefix || '',
      description: nextFile.description || '',
      generationType: nextFile.generationType || '',
      schemaType: nextFile.schemaType || 'schema',
    });
    setPendingFileForMetadata(nextFile.fileObj);
    setPendingMetadataFileId(nextFileId);
    setShowMetadataForm(true);
  }, [files, isMetadataLoading, pendingMetadataQueue, showMetadataForm]);

  useEffect(() => {
    if (!didRestoreJobsRef.current || resumedPersistedJobsRef.current || !files.length) return;
    const resumableJobs = [];
    const staleFileIds = [];

    files.forEach((file) => {
      const status = pipelineStatus[file.fileId];
      const taskId = status?.taskId || file?.taskId;
      if (!taskId || !startedFiles.has(file.fileId) || !status) return;
      const retainedFile = { ...file, taskId };
      if (isResumablePersistedJob(retainedFile, status)) {
        resumableJobs.push(retainedFile);
        return;
      }
      if (!isTerminalPipelineStatus(status)) {
        staleFileIds.push(file.fileId);
      }
    });

    resumedPersistedJobsRef.current = true;

    if (staleFileIds.length) {
      setPipelineStatus((prev) => {
        const next = { ...prev };
        staleFileIds.forEach((fileId) => {
          next[fileId] = {
            ...(next[fileId] || {}),
            committing: false,
            resumeExpired: true,
            message: 'Previous session found. Re-run status or restart this file to continue safely.',
            lastUpdatedAt: new Date().toISOString(),
          };
        });
        return next;
      });
    }

    resumableJobs.forEach((file) => {
      pollPipelineProgress(file.taskId, file.fileId);
    });
  }, [files, pipelineStatus, pollPipelineProgress, startedFiles]);

  const verifiedGovernedRunsRef = useRef(new Set());
  useEffect(() => {
    const active = Object.entries(pipelineStatus).filter(([, status]) => status.dataJobRunId && (['queued', 'running'].includes(status.status) || !verifiedGovernedRunsRef.current.has(status.dataJobRunId)));
    if (!active.length) return undefined;
    let cancelled = false;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      const outcomes = await Promise.all(active.map(async ([fileId, previous]) => {
        try {
          const response = await dataPipelineAPI.getRun(previous.dataJobRunId, { signal: controller.signal });
          const run = response.data;
          if (run?.run_id !== previous.dataJobRunId) throw new Error('Run identity mismatch');
          verifiedGovernedRunsRef.current.add(run.run_id);
          return [fileId, governedRunStatus(run)];
        } catch (failure) {
          return [fileId, { message: 'Run status unavailable. Inspect this run in Data Flow before retrying.' }];
        }
      }));
      if (!cancelled && isMountedRef.current) setPipelineStatus(current => {
        const updated = { ...current };
        for (const [fileId, status] of outcomes) if (updated[fileId]) updated[fileId] = { ...updated[fileId], ...status };
        return updated;
      });
    }, 5000);
    return () => { cancelled = true; clearTimeout(timer); controller.abort(); };
  }, [pipelineStatus, isMountedRef]);

  const isRunnableUpload = useCallback(file => {
    if (!file.fileObj || startedFiles.has(file.fileId) || ontologyRegistrationsRef.current.has(file.fileId)) return false;
    if ((file.workflowId || selectedWorkflow) !== selectedWorkflow) return false;
    const status = pipelineStatus[file.fileId] || {};
    if (status.outcomeUnknown || status.registered || status.importChange?.submitted || ['completed', 'processing', 'running'].includes(status.status)) return false;
    if (selectedWorkflow === 'ontology.create') return !file.pendingMetadata;
    if (selectedWorkflow === 'instance.import') return !getAlignmentPolicy(file.name).isDirectOntology;
    if (selectedWorkflow === 'document.unstructured') return inferFileTypeFromExtension(file.name) === 'document';
    if (selectedWorkflow === 'architecture.archimate') return inferFileTypeFromExtension(file.name) === 'archimate' || getFileExtensionFromName(file.name) === '.xml';
    return false;
  }, [startedFiles, selectedWorkflow, pipelineStatus]);

  const startAllImports = async () => {
    const workflow = workflowOptions.find(w => w.id === selectedWorkflow) || resolveWorkflow(selectedWorkflow);
    if (workflow?.status !== 'available') {
      setError(`${getWorkflowDisplayName(selectedWorkflow)} is not connected to backend services yet. Use Import instance graph or Create ontology for current execution.`);
      return;
    }

    const filesToImport = files.filter(isRunnableUpload);
    if (filesToImport.length === 0) {
      setError(selectedWorkflow === 'ontology.create'
        ? 'Complete ontology details before starting registration.'
        : 'All files have already been started');
      return;
    }

    for (const file of filesToImport) {
      if (selectedWorkflow === 'ontology.create') {
        await startOntologyRegistration(file);
      } else if (selectedWorkflow === 'document.unstructured') {
        await startDocumentPipeline(file);
      } else {
        await startImport(file);
      }
    }
  };

  const commitImport = async taskId => {
    const token=getCredentialProfile('INGESTION_WRITE_TOKEN');
    if(!token){setError('Connect import approval access in Admin.');return;}
    try {
      const {data}=await apiClient.post(buildSemanticServiceUrl('ingestion',`/api/v1/import/${encodeURIComponent(taskId)}/change/submit`),{}, {headers:{Authorization:`Bearer ${token}`}});
      if (data?.task_id === taskId && data?.change_request?.state === 'submitted') onChangeSubmitted?.();
      if(data?.preview_id!==taskId||data.task_id!==taskId)throw new Error('Import request outcome is unverified. Inspect Change Control.');
      setConfirmingImport(null);
      setPipelineStatus(previous => Object.fromEntries(Object.entries(previous).map(([id, status]) => [
        id, status.taskId === taskId ? { ...status, importChange: { ...status.importChange,
          task_id: taskId, request_number: data.change_request?.request_number, submitted: true },
          message: 'Awaiting CR review' } : status,
      ])));
    } catch(error) {setError(withApiRequestId('Import request was not confirmed. Retry to retrieve the same retained request.',error));}
  };

  const removeFile = (fileId) => {
    if (dependencyTarget?.fileId === fileId) {
      setDependencyTarget(null); setXsdDependencies([]); setXsdDependencyPaths('');
    }
    const fileStatus = pipelineStatus[fileId];
    if (fileStatus?.taskId) {
      clearPoller(`${fileStatus.taskId}:${fileId}`);
    }

    setPendingMetadataQueue(prev => prev.filter(id => id !== fileId));
    if (pendingMetadataFileId === fileId) {
      setShowMetadataForm(false);
      setPendingFileForMetadata(null);
      setPendingMetadataFileId('');
      setMetadataFormPrefill(null);
    }

    // Cancel task if in progress
    if (fileStatus?.taskId && fileStatus?.status === 'processing') {
      const queuedFile = files.find(item => item.fileId === fileId);
      const cancelRequest = queuedFile?.workflowId === 'document.unstructured'
        ? API_METHODS.document.cancelJob(fileStatus.taskId, ingestionWriteToken || getCredentialProfile('INGESTION_WRITE_TOKEN'))
        : apiClient.post(replaceParams(API.import.cancel, { task_id: fileStatus.taskId }), {});
      cancelRequest
        .catch(err => console.warn('Cancel failed:', err));
    }

    setFiles(prev => prev.filter(f => f.fileId !== fileId));
    setStartedFiles(prev => {
      const updated = new Set(prev);
      updated.delete(fileId);
      return updated;
    });
  };

  const getStatusBadge = (stage, progress, error, backendStage, committing, commitError, commitPhase, status) => {
    if (status?.persistenceWarning) return { text: 'Status not saved', bg: '#FFF8E1', color: '#805500' };
    if (committing || (commitPhase && commitPhase !== 'complete' && commitPhase !== 'error')) {
      const phaseLabel = getCommitPhaseLabel(commitPhase);
      return { text: phaseLabel ? `Loading  /  ${phaseLabel}` : 'Loading to knowledge graph...', bg: '#FFF8E1', color: '#F57F17' };
    }
    if (commitError || commitPhase === 'error') {
      return { text: 'Commit Retry Needed', bg: '#FFEBEE', color: C.red };
    }
    if (error) {
      return { text: 'Attention Needed', bg: '#FFEBEE', color: C.red };
    }
    if (status?.governedImport && !status.committed && ['completed', 'quality_warning'].includes(status.status || status.backendStage)) {
      return { text: 'Validated — awaiting publication', bg: '#FFF8E1', color: '#805500' };
    }
    if (backendStage === 'preview' || backendStage === 'verify' || stage === 'validate' || stage === 'verify') {
      return { text: 'Awaiting load approval', bg: '#E8F5E9', color: C.green };
    }
    if (importJobState(status) === 'completed') {
      return { text: 'Complete', bg: '#E8F5E9', color: C.green };
    }
    if (progress > 0) {
      return { text: 'Processing', bg: '#E3F2FD', color: C.primaryText };
    }
    return { text: 'Pending', bg: C.bg, color: C.textMuted };
  };

  const formatFileSize = (bytes) => {
    if (bytes === 0) return '0 B';
    const k = 1024;
    const sizes = ['B', 'KB', 'MB', 'GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(k));
    return Math.round((bytes / Math.pow(k, i)) * 100) / 100 + ' ' + sizes[i];
  };

  const getImportTimeoutMs = () => {
    return 900 * 1000;
  };

  const getCommitPhaseLabel = (phase) => {
    switch (phase) {
      case 'prepare':
        return 'Preparing';
      case 'nodes':
        return 'Writing entities';
      case 'relationships':
        return 'Writing relationships';
      case 'ontology-linking':
        return 'Linking ontology';
      case 'verification':
        return 'Verifying';
      case 'complete':
        return 'Complete';
      case 'queued':
        return 'Queued';
      case 'error':
        return 'Attention needed';
      default:
        return '';
    }
  };

  const formatBatchProgress = (batchProgress) => {
    if (!batchProgress?.total_batches) return '';
    const scope = batchProgress.scope ? `${batchProgress.scope} ` : '';
    return `${scope}${batchProgress.batch_index || 0}/${batchProgress.total_batches}`;
  };

  const downloadOntologyExport = async (taskId, format = 'ttl', registered = false) => {
    if (!taskId) return;
    try {
      const response = registered
        ? await API_METHODS.ontology.exportRegistered(taskId, format)
        : await API_METHODS.import.exportOWL(taskId, format);
      const blob = response.data instanceof Blob ? response.data : new Blob([response.data]);
      const disposition = response.headers?.['content-disposition'] || '';
      const match = disposition.match(/filename="?([^";]+)"?/i);
      const filename = match?.[1] || `ontology_${taskId}.${format}`;
      const url = window.URL.createObjectURL(blob);
      const anchorEl = document.createElement('a');
      anchorEl.href = url;
      anchorEl.download = filename;
      document.body.appendChild(anchorEl);
      anchorEl.click();
      anchorEl.remove();
      window.URL.revokeObjectURL(url);
    } catch (err) {
      const detail = err?.response?.data?.detail || err.message || 'Export failed';
      setError(String(detail));
    }
  };

  const isCommitInFlight = (status = {}) =>
    !!(status.persistenceWarning || status.committing || (status.commitPhase && status.commitPhase !== 'complete' && status.commitPhase !== 'error'));

  const isReadyToLoad = (status = {}) =>
    !!(
      !status.error &&
      !status.committed &&
      (status.backendStage === 'preview' || status.backendStage === 'verify' || status.stage === 'validate' || status.stage === 'verify')
    );

  const isProcessingJob = (status = {}) =>
    !!(
      !status.error &&
      !status.commitError &&
      !isCommitInFlight(status) &&
      !isReadyToLoad(status) &&
      !isTerminalPipelineStatus(status)
    );

  const activeWorkflow = useMemo(
    () => workflowOptions.find(w => w.id === selectedWorkflow) || workflowOptions[0] || resolveWorkflow(selectedWorkflow),
    [workflowOptions, selectedWorkflow]
  );
  const primaryWorkflows = useMemo(
    () => workflowOptions.filter((workflow) => PRIMARY_WORKFLOW_IDS.has(workflow.id)),
    [workflowOptions]
  );
  const fallbackWorkflow = useMemo(
    () => activeWorkflow || resolveWorkflow(selectedWorkflow) || {
      id: selectedWorkflow || 'workflow',
      title: getWorkflowDisplayName(selectedWorkflow),
      label: getWorkflowDisplayName(selectedWorkflow),
      description: 'Select a workflow to continue.',
      prerequisite: '',
      execution: '',
      icon: Play,
    },
    [activeWorkflow, selectedWorkflow]
  );
  const activePipelineStages = useMemo(
    () => buildWorkflowStages(fallbackWorkflow).map((stage, index) =>
      selectedWorkflow === 'instance.import' && index === 2
        ? { ...stage, title: 'Review load', label: 'Review load', description: 'Review the retained load in Change Control.' } : stage),
    [fallbackWorkflow, selectedWorkflow]
  );
  const fileStatusIndex = useMemo(() => {
    const index = new Map();
    files.forEach((file) => {
      index.set(file.fileId, pipelineStatus[file.fileId] || { stage: 'upload', progress: 0 });
    });
    return index;
  }, [files, pipelineStatus]);
  const contextFile = useMemo(
    () => files.find(f => !startedFiles.has(f.fileId)) || files[0] || pendingFileForMetadata,
    [files, startedFiles, pendingFileForMetadata]
  );
  const recommendedWorkflowId = contextFile ? recommendWorkflowForFile(contextFile.name) : selectedWorkflow;
  const isStepContext = mappingFileTypeContext === 'step' || files.some((file) => inferFileTypeFromExtension(file.name) === 'step');
  const ap242OntologyOption = useMemo(
    () => availableOntologies.find((ontology) => {
      const values = [
        ontology.optionValue,
        ontology.id,
        ontology.prefix,
        ontology.name,
        ontology.ontology_id,
        ontology.ontology_name,
      ].map((value) => String(value || '').toLowerCase());
      return values.some((value) => value.includes('step_ap242_mbd3d') || value.includes('ap242'));
    }) || null,
    [availableOntologies],
  );
  const canRunSelectedWorkflow = fallbackWorkflow.status === 'available';
  const pendingFileCount = useMemo(
    () => files.filter(isRunnableUpload).length,
    [files, isRunnableUpload]
  );
  const workflowBlockReason = (() => {
    if (!canRunSelectedWorkflow) {
      return `${fallbackWorkflow.title} is not connected to backend services yet.`;
    }
    if (isImportWorkflow(selectedWorkflow)) {
      if (pendingFileCount === 0) {
        const scopedFiles=files.filter(file=>(file.workflowId||'instance.import')===selectedWorkflow);
        const uncertain = scopedFiles.find(file => pipelineStatus[file.fileId]?.outcomeUnknown);
        if (uncertain) return 'An earlier submission has an unverified outcome. Check its server status before retrying.';
        const restored = scopedFiles.find(file => file.persisted && !file.fileObj && !pipelineStatus[file.fileId]?.registered && ['pending', 'failed', undefined].includes(pipelineStatus[file.fileId]?.status));
        if (restored) return 'Re-attach the original source file using its upload row. Refresh preserves history, not browser file attachments.';
        return 'Add at least one new file to start this workflow.';
      }
      return '';
    }
    return '';
  })();
  const jobSummary = useMemo(() => files.reduce((summary, file) => {
    const state = importJobState(fileStatusIndex.get(file.fileId) || {}, startedFiles.has(file.fileId));
    summary[state] += 1;
    return summary;
  }, { active: 0, completed: 0, failed: 0, pending: 0, awaitingReview: 0 }), [files, startedFiles, fileStatusIndex]);
  const activeProcessingCount = jobSummary.active;
  const activeJobs = useMemo(() => files
    .map(file => ({ file, status: fileStatusIndex.get(file.fileId) || {} }))
    .filter(({ file, status }) => importJobState(status, startedFiles.has(file.fileId)) === 'active'),
  [files, fileStatusIndex, startedFiles]);
  const workflowFiles = useMemo(() => files.filter(file =>
    (file.workflowId || 'instance.import') === selectedWorkflow), [files, selectedWorkflow]);
  const stageFileCounts = useMemo(() => {
    const counts = new Map(activePipelineStages.map(stage => [stage.id, 0]));
    workflowFiles.forEach((file) => {
      const status = fileStatusIndex.get(file.fileId) || {};
      const currentStage = status.stage || 'upload';
      const frontendStage = backendToFrontendStage[currentStage] || currentStage;
      activePipelineStages.forEach((stage) => {
        if (stage.backendIds.includes(currentStage) || stage.backendIds.includes(frontendStage)) {
          counts.set(stage.id, (counts.get(stage.id) || 0) + 1);
        }
      });
    });
    return counts;
  }, [activePipelineStages, fileStatusIndex, workflowFiles]);
  const selectedStageFiles = useMemo(() => {
    const stage = activePipelineStages.find(s => s.id === selectedStage);
    if (!stage) return [];
    return workflowFiles.filter((f) => {
      const status = fileStatusIndex.get(f.fileId) || {};
      const currentStage = status.stage || 'upload';
      const frontendStage = backendToFrontendStage[currentStage] || currentStage;
      return stage.backendIds.includes(currentStage) || stage.backendIds.includes(frontendStage);
    });
  }, [activePipelineStages, fileStatusIndex, workflowFiles, selectedStage]);
  const activePipelineStageIds = useMemo(
    () => activePipelineStages.map(stage => stage.id).join('|'),
    [activePipelineStages]
  );

  useEffect(() => {
    if (!activePipelineStages.some(stage => stage.id === selectedStage)) {
      setSelectedStage(activePipelineStages[0]?.id || 'upload');
    }
  }, [activePipelineStageIds, activePipelineStages, selectedStage]);


  return (
    <div className={selectedWorkflow === 'instance.link' ? 'import-link-page' : undefined} style={{ background: C.bg, minHeight: '100%', padding: 0, boxSizing: 'border-box' }}>
      {intakeChangeId && !changeId && <nav aria-label="Import change navigation">
        <a className="eif-button eif-button--secondary" href={`#/change-control?record_source=import_changes&record=${encodeURIComponent(intakeChangeId)}`}>Back to change</a>
      </nav>}
      {/* Ontology Metadata Form Modal */}
      {showMetadataForm && (
        <OntologyMetadataForm
          sourceFormat={files.find(file=>file.fileId===pendingMetadataFileId)?.sourceFormat}
          selectedFile={pendingFileForMetadata}
          onSubmit={handleMetadataSubmit}
          onCancel={() => {
            if (pendingMetadataFileId) {
              setPendingMetadataQueue(prev => prev.filter(id => id !== pendingMetadataFileId));
              setPipelineStatus(prev => ({
                ...prev,
                [pendingMetadataFileId]: {
                  ...(prev[pendingMetadataFileId] || {}),
                  stage: 'upload',
                  backendStage: 'upload',
                  progress: 0,
                  status: 'pending',
                  message: 'Ontology details required before registration.',
                  error: false,
                }
              }));
            }
            setMetadataFormPrefill(null);
            setShowMetadataForm(false);
            setPendingFileForMetadata(null);
            setPendingMetadataFileId('');
          }}
          initialValues={{ ...metadataFormPrefill, generationType: metadataFormPrefill?.generationType || 'owl' }}
          isLoading={isMetadataLoading}
          formTitle="Ontology Metadata"
          ontologyNamePlaceholder="e.g., Product Model"
          prefixPlaceholder="Automatic from source namespace"
        />
      )}

      {!showMetadataForm && (
      <div>
      {/* Compact workflow selector */}
      <div className="import-workflow-selector" style={{
        background: C.surface,
        border: `1px solid ${C.border}`,
        borderRadius: '6px',
        padding: '8px',
        marginBottom: '8px',
      }}>
        <div style={{
          display: 'flex',
          alignItems: 'center',
          gap: '6px',
          flexWrap: 'wrap',
          marginBottom: '8px',
        }}>
          <span style={{
            fontSize: '12px',
            fontWeight: '800',
            color: C.textPrimary,
            marginRight: '2px',
          }}>
            Workflow
          </span>
          {primaryWorkflows.map((workflow) => {
            const Icon = workflow.icon;
            const isActive = isImportWorkflow(selectedWorkflow) && workflow.id === workflowFamilyId(activeWorkflow);
            const isRecommended = workflow.id === workflowFamilyId(recommendedWorkflowId);
            return (
              <button
                key={workflow.id}
                aria-label={workflow.title}
                aria-pressed={isActive}
                type="button"
                onClick={() => setSelectedWorkflow(workflow.id)}
                style={{
                  border: `1px solid ${isActive ? C.primary : C.border}`,
                  background: isActive ? C.primary : C.bg,
                  color: isActive ? 'var(--ui-on-primary, #fff)' : C.textPrimary,
                  borderRadius: '4px',
                  padding: '5px 8px',
                  cursor: 'pointer',
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '6px',
                  minHeight: '30px',
                }}
                title={workflow.description}
              >
                <Icon size={13} strokeWidth={2.4} />
                <span style={{ fontSize: '12px', fontWeight: '800', whiteSpace: 'nowrap' }}>
                  {workflow.title}
                </span>
                {isRecommended && (
                  <span style={{
                    fontSize: '12px',
                    fontWeight: '800',
                    color: isActive ? 'var(--ui-on-primary, #fff)' : C.primary,
                    background: isActive ? 'rgba(255,255,255,0.16)' : 'var(--ui-surface, #FFFFFF)',
                    border: `1px solid ${isActive ? 'rgba(255,255,255,0.26)' : C.primaryLight}`,
                    borderRadius: '999px',
                    padding: '1px 5px',
                  }}>
                    Suggested
                  </span>
                )}
              </button>
            );
          })}

        </div>
        {selectedWorkflow==='ontology.create'&&<label>Source format<select aria-label="Ontology source format" value={ontologySourceFormat} onChange={e=>setOntologySourceFormat(e.target.value)}><option value="auto">Detect schema or ontology format</option><option value="xmi">SysML XML / XMI</option></select></label>}
        {['instance.import', 'architecture.archimate'].includes(selectedWorkflow) && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px', flexWrap: 'wrap' }}>
            <label htmlFor="instance-source-adapter">Source format</label>
            <select id="instance-source-adapter" value={selectedWorkflow==='architecture.archimate'?selectedWorkflow:instanceSourceProfile} onChange={event => {const value=event.target.value;setInstanceSourceProfile(value==='instance.import'?'auto':value);setSelectedWorkflow(value==='architecture.archimate'?value:'instance.import');}}>
              <option value="auto">Detect from source file</option>
              <option value="records">JSON or XML records with links</option>
              <option value="plmxml">PLMXML (.xml)</option>
              <option value="sysml-v1">SysML model (.xmi, .mdxml, .xml)</option>
              <option value="qif">QIF XML instances</option>
              <option value="architecture.archimate">ArchiMate Model Exchange XML</option>
            </select>

          </div>
        )}

      </div>

      <div style={{
        background: C.surface,
        border: `1px solid ${C.border}`,
        borderRadius: '4px',
        padding: '8px 10px',
        marginBottom: '10px',
      }}>
        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(120px, 1fr))',
          gap: '8px',
          marginBottom: activeJobs.length > 0 ? '10px' : 0,
        }}>
          {[
            { label: 'Active jobs (all workflows)', value: jobSummary.active, color: C.primaryText },
            { label: 'Awaiting load approval', value: jobSummary.awaitingReview, color: C.orange },
            { label: 'Completed', value: jobSummary.completed, color: C.green },
            { label: 'Needs attention', value: jobSummary.failed, color: C.red },
            { label: 'Queued', value: jobSummary.pending, color: C.orange },
          ].map((item) => (
            <div
              key={item.label}
              style={{
                minWidth: 0,
                border: `1px solid ${C.border}`,
                borderRadius: '4px',
                padding: '8px',
                background: C.bg,
              }}
            >
              <div style={{ fontSize: '12px', color: C.textSec, marginBottom: '4px' }}>{item.label}</div>
              <div style={{ fontSize: '18px', fontWeight: 700, color: item.color }}>{item.value}</div>
            </div>
          ))}
        </div>

        {jobSummary.awaitingReview > 0 && <p role="status">{jobSummary.awaitingReview} parsed imports are waiting for your review.</p>}
        {activeJobs.length > 0 && (
          <div style={{
            display: 'grid',
            gap: '8px',
          }}>
            {activeJobs.map(({ file, status }) => {
              const batchLabel = formatBatchProgress(status.batchProgress);
              const phaseLabel = getCommitPhaseLabel(status.commitPhase) || getStageLabel(status.stage);
              const countsLabel = status.commitMetrics
                ? `${(status.commitMetrics.nodes_written || status.stats?.entities_found || 0).toLocaleString()} nodes  /  ${(status.commitMetrics.relationships_written || status.stats?.relationships_found || 0).toLocaleString()} rels`
                : `${(status.stats?.entities_found || 0).toLocaleString()} entities  /  ${(status.stats?.relationships_found || 0).toLocaleString()} rels`;
              return (
                <div
                  key={`job-${file.fileId}`}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'minmax(220px, 1.6fr) minmax(0, 1fr) minmax(0, 1fr)',
                    gap: '10px',
                    alignItems: 'center',
                    border: `1px solid ${C.border}`,
                    borderRadius: '4px',
                    padding: '8px 10px',
                    background: '#FBFCFE',
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: '12px', fontWeight: 700, color: C.textPrimary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {file.name}
                    </div>
                    <div style={{ fontSize: '12px', color: C.textSec, marginTop: '2px' }}>
                      {typeof status.message==='string' ? status.message.replace(/\bNeo4j\b/gi,'knowledge graph') : 'Running...'}
                    </div>
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: '12px', color: C.textSec }}>Commit phase</div>
                    <div style={{ fontSize: '12px', fontWeight: 700, color: C.textPrimary }}>
                      {phaseLabel || getStageLabel(status.stage)}
                      {batchLabel ? `  /  ${batchLabel}` : ''}
                    </div>
                  </div>
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontSize: '12px', color: C.textSec }}>Counts</div>
                    <div style={{ fontSize: '12px', fontWeight: 700, color: C.textPrimary }}>
                      {countsLabel}
                    </div>
                  </div>

                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Pipeline Stages Workflow */}
      <div style={{
        background: C.surface,
        border: `1px solid ${C.border}`,
        borderRadius: '4px',
        padding: '8px 10px',
        marginBottom: '10px',
      }}>
        <p style={{ fontSize: '12px', fontWeight: '600', color: C.textPrimary, margin: '0 0 8px 0', textTransform: 'uppercase', letterSpacing: '0.5px' }}>
          Stages
        </p>
        <div style={{
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
        }}>
          {activePipelineStages.map((stage, idx) => {
            const filesAtStage = stageFileCounts.get(stage.id) || 0;
            const isSelected = selectedStage === stage.id;

            // Calculate max current stage index
            let maxCurrentIdx = -1;
            const workflowStartedIds = workflowFiles.filter(file => startedFiles.has(file.fileId)).map(file => file.fileId);
            const hasStartedFiles = workflowStartedIds.length > 0;
            if (hasStartedFiles) {
              const currentIndices = workflowStartedIds
                .map(fId => {
                  const s = pipelineStatus[fId];
                  const currentStage = s?.stage || 'upload';
                  return activePipelineStages.findIndex(st =>
                    st.backendIds.includes(currentStage) || st.backendIds.includes(backendToFrontendStage[currentStage])
                  );
                });
              maxCurrentIdx = Math.max(...currentIndices, -1);
            }

            // Determine arrow color based on current stage
            let arrowColor = C.border; // default: upcoming
            if (idx < maxCurrentIdx) {
              arrowColor = C.green; // completed
            } else if (idx === maxCurrentIdx) {
              arrowColor = C.orange; // current
            }

            return (
              <React.Fragment key={stage.id}>
                {/* Stage item - fixed width for alignment */}
                <div
                  role="group" aria-label={`${stage.label}: ${filesAtStage} files`}
                  onClick={() => setSelectedStage(stage.id)}
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    width: '58px',
                    cursor: 'pointer',
                    textAlign: 'center',
                  }}
                >
                  {/* Stage circle */}
                  <div
                    style={{
                      width: '24px',
                      height: '24px',
                      borderRadius: '50%',
                      background: (() => {
                        if (isSelected) return C.primary;
                        if (idx < maxCurrentIdx) return C.green; // completed
                        if (idx === maxCurrentIdx) return C.orange; // current
                        return C.bg; // upcoming
                      })(),
                      color: (idx <= maxCurrentIdx || isSelected) ? 'var(--ui-on-primary, #fff)' : C.textPrimary,
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      fontWeight: '700',
                      fontSize: '12px',
                      flexShrink: 0,
                      border: `2px solid ${(idx === maxCurrentIdx && !isSelected) ? C.orange : (isSelected ? C.primary : C.borderDark)}`,
                      transition: 'all 0.3s ease',
                      boxShadow: isSelected ? `0 0 0 2px ${C.primaryLight}` : (idx <= maxCurrentIdx ? `0 0 0 2px rgba(40, 167, 69, 0.2)` : 'none'),
                    }}
                  >
                    {idx + 1}
                  </div>

                  {/* Stage label */}
                  <div style={{
                    fontSize: '12px',
                    fontWeight: '600',
                    color: (() => {
                      if (isSelected) return C.primary;
                      if (idx < maxCurrentIdx) return C.green; // completed
                      if (idx === maxCurrentIdx) return C.orange; // current
                      return C.textPrimary; // upcoming
                    })(),
                    marginTop: '3px',
                    lineHeight: '1.2',
                    transition: 'color 0.3s ease',
                  }}>
                    {stage.label}
                  </div>
                  {/* Stage description */}
                  <div style={{
                    fontSize: '12px',
                    color: C.textMuted,
                    marginTop: '1px',
                    lineHeight: '1.2',
                  }}>
                    {stage.description}
                  </div>
                  {/* File count badge */}
                  {filesAtStage > 0 && (
                    <div style={{
                      fontSize: '12px',
                      fontWeight: '700',
                      color: 'var(--ui-on-primary, #fff)',
                      background: C.primary,
                      borderRadius: '8px',
                      padding: '1px 6px',
                      marginTop: '4px',
                    }}>
                      {filesAtStage}
                    </div>
                  )}
                </div>

                {/* Arrow connector (except last) */}
                {idx < activePipelineStages.length - 1 && (
                  <div style={{
                    flex: 1,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    height: '24px',
                    minWidth: '12px',
                  }}>
                    <div style={{
                      width: '100%',
                      height: '2px',
                      background: arrowColor,
                      position: 'relative',
                      transition: 'background 0.3s ease',
                    }}>
                      <div style={{
                        position: 'absolute',
                        right: '-3px',
                        top: '-3px',
                        width: 0,
                        height: 0,
                        borderLeft: `6px solid ${arrowColor}`,
                        borderTop: '4px solid transparent',
                        borderBottom: '4px solid transparent',
                        transition: 'border-left-color 0.3s ease',
                      }} />
                    </div>
                  </div>
                )}
              </React.Fragment>
            );
          })}
        </div>

        {/* Selected Stage Details */}
        {selectedStage && (
          <div style={{
            marginTop: '8px',
            paddingTop: '8px',
            borderTop: `1px solid ${C.border}`,
          }}>
            {(() => {
              const stage = activePipelineStages.find(s => s.id === selectedStage);
              return (
                <div>
                  <div style={{
                    fontSize: '12px',
                    fontWeight: '600',
                    color: C.textPrimary,
                    marginBottom: '4px',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                  }}>
                    <span>{stage?.label} - Files in this stage: {selectedStageFiles.length}</span>
                    {isImportWorkflow(selectedWorkflow) && selectedStage === activePipelineStages[0]?.id && (
                      <button
                        onClick={() => fileInputRef.current?.click()}
                        style={{
                          padding: '2px 8px',
                          background: C.primary,
                          color: 'var(--ui-on-primary, #fff)',
                          border: 'none',
                          borderRadius: '2px',
                          fontSize: '12px',
                          fontWeight: '600',
                          cursor: 'pointer',
                        }}
                      >
                        + Add Files
                      </button>
                      )}
                  </div>
                  {selectedStageFiles.length > 0 ? (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: '4px' }}>
                      {selectedStageFiles.map(f => (
                        <div key={f.fileId} style={{
                          background: '#E8F1FC',
                          border: `1px solid ${C.primary}`,
                          borderRadius: '3px',
                          padding: '2px 6px',
                          fontSize: '12px',
                          color: C.primaryText,
                          fontWeight: '500',
                        }}>
                          {f.name}{f.pendingMetadata ? ' (pending metadata)' : ''}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div style={{
                      fontSize: '12px',
                      color: C.textMuted,
                      fontStyle: 'italic',
                    }}>
                      {selectedWorkflow === 'ontology.create'
                        ? 'Upload an XSD, OWL, RDF, TTL, XMI, or EXPRESS file, then enter an ontology name. The namespace prefix is automatic unless you choose an override.'
                        : isImportWorkflow(selectedWorkflow)
                          ? 'No files in this stage yet'
                          : 'This workflow runs from the selected ontology or retained artifacts.'}
                    </div>
                  )}
                </div>
              );
            })()}
          </div>
        )}
      </div>

      {/* Error message */}
      {error && (
        <div style={{
          background: '#FFEBEE',
          border: `2px solid ${C.red}`,
          borderRadius: '6px',
          padding: '12px 16px',
          marginBottom: '20px',
          fontSize: '12px',
          color: C.red,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          fontWeight: '500',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flex: 1 }}>
            <AlertTriangle size={14} aria-hidden="true" />
            <span>{error}</span>
          </div>
          <button
            onClick={() => setError(null)}
            style={{
              background: 'transparent',
              border: 'none',
              color: C.red,
              cursor: 'pointer',
              padding: '0 0 0 10px',
              fontSize: '20px',
              fontWeight: '300',
              lineHeight: '1',
            }}
            title="Dismiss error"
          >
            Close
          </button>
        </div>
      )}

      {/* File upload input - hidden */}
      <input
        ref={fileInputRef}
        type="file"
        multiple
        onChange={handleFileInput}
        accept={supportedFormats.map(f => f.ext).join(',')}
        style={{ display: 'none' }}
      />

      {selectedWorkflow === 'ontology.create' && (
      <div style={{
        background: C.surface,
        border: `1px solid ${C.border}`,
        borderRadius: '4px',
        padding: '8px 10px',
        marginBottom: '8px',
        display: 'flex',
        alignItems: 'center',
        gap: '8px',
        flexWrap: 'wrap',
      }}>
        <div style={{ minWidth: 0, flex: '1 1 420px' }}>
          <div style={{ fontSize: '12px', fontWeight: '700', color: C.textPrimary }}>
            Ontology registration workflow
          </div>
          <div style={{ fontSize: '12px', color: C.textSec, lineHeight: 1.45, marginTop: '2px' }}>
            Use this flow for ontology or schema sources only. Namespace capture, preview, and registration happen here; instance ingestion stays in
            <span style={{ color: C.primaryText, fontWeight: '700' }}> Import instance graph</span>.
          </div>
          {!dependencyTarget && <ol><li>Choose Add Files and select your schema files. Multiple XSDs become one ontology registration.</li><li>Enter the ontology name, review the automatic namespace prefix (or optionally override it), then save the details.</li><li>Choose Start on the upload row. If a referenced XSD is missing, the app will ask for its containing folder.</li><li>After registration, review, approve and publish using the controls on that row.</li></ol>}
          {dependencyTarget && <XsdDependencies key={dependencyTarget.fileId} files={xsdDependencies} paths={xsdDependencyPaths} disabled={workflowLoading}
            selectedRoot={dependencyTarget?.fileObj}
            selectedSources={dependencyTarget ? xsdFolderBundlesRef.current.get(dependencyTarget.fileObj)?.sources : null}
            onRoot={(_root, bundle) => {
              const target = dependencyTarget;
              xsdFolderBundlesRef.current.set(target.fileObj, bundle);
              setDependencyTarget(null);
              startOntologyRegistration(target);
            }}
            onChange={(nextFiles, nextPaths) => {
              setXsdDependencies(nextFiles); setXsdDependencyPaths(nextPaths);
              const previous = xsdFolderBundlesRef.current.get(dependencyTarget.fileObj);
              xsdFolderBundlesRef.current.set(dependencyTarget.fileObj, {
                ...previous, root: dependencyTarget.fileObj, files: nextFiles, paths: nextPaths,
              });
            }} />}
          {dependencyTarget && <button type="button" onClick={() => setDependencyTarget(null)}>Back to upload list</button>}
          {ontologyCatalogState.message && (
            <div style={{
              fontSize: '12px',
              color: ontologyCatalogState.stale ? C.orange : C.textSec,
              marginTop: '4px',
            }}>
              {ontologyCatalogState.message}
            </div>
          )}
        </div>
        <button
          type="button"
          onClick={() => loadOntologyOptions({ forceLive: true })}
          disabled={ontologyCatalogState.loading}
          style={{
            padding: '4px 10px',
            background: '#fff',
            color: C.primaryText,
            border: `1px solid ${C.borderDark}`,
            borderRadius: '3px',
            fontSize: '12px',
            fontWeight: '700',
            cursor: ontologyCatalogState.loading ? 'not-allowed' : 'pointer',
            opacity: ontologyCatalogState.loading ? 0.6 : 1,
            display: 'inline-flex',
            alignItems: 'center',
            gap: '4px',
          }}
        >
          <RefreshCw size={12} /> Refresh ontology list
        </button>
        <button
          type="button"
          onClick={startAllImports}
          hidden={!!dependencyTarget}
          disabled={!!workflowBlockReason || workflowLoading}
          style={{
            padding: '4px 12px',
            background: (workflowBlockReason || workflowLoading) ? C.textMuted : C.green,
            color: '#fff',
            border: 'none',
            borderRadius: '3px',
            fontSize: '12px',
            fontWeight: '700',
            cursor: (workflowBlockReason || workflowLoading) ? 'not-allowed' : 'pointer',
            opacity: (workflowBlockReason || workflowLoading) ? 0.5 : 1,
            whiteSpace: 'nowrap',
          }}
        >
          {workflowLoading ? 'Running...' : 'Register ontology'}
        </button>
      </div>
      )}

      {/* Structural import kickoff */}
      {selectedWorkflow === 'instance.import' && (
      <details style={{
        background: C.surface,
        border: `1px solid ${C.border}`,
        borderRadius: '4px',
        padding: '6px 10px',
        marginBottom: '8px',
        display: 'flex',
        alignItems: 'center',
        gap: '8px',
        flexWrap: 'wrap',
      }}>
        <summary>Instance preparation guidance</summary>
        <div style={{ minWidth: 0, flex: '1 1 420px' }}>
          <div style={{ fontSize: '12px', fontWeight: '700', color: C.textPrimary }}>
            Structural import only
          </div>
          <div style={{ fontSize: '12px', color: C.textSec, lineHeight: 1.45, marginTop: '2px' }}>
            Files load first as source-faithful instance data. Ontology selection and semantic linking now happen in
            <span style={{ color: C.primaryText, fontWeight: '700' }}> Link instances to ontology</span>.
          </div>
          {isStepContext && (
            <div style={{
              marginTop: '6px',
              padding: '6px 8px',
              border: `1px solid ${ap242OntologyOption ? C.border : C.orange}`,
              borderRadius: '4px',
              background: ap242OntologyOption ? C.bg : '#FFF8E1',
              color: C.textPrimary,
              fontSize: '12px',
              lineHeight: 1.45,
            }}>
              <strong>STEP/AP242 guidance:</strong> 1. Run validation. 2. Review the run in Data Flow, then open its Change Control link. 3. After a publication receipt is retained, open <strong>Link instances to ontology</strong>. 4. Select the published source and <strong>{ap242OntologyOption?.name || 'AP242 Domain Model'}</strong>. 5. Review and publish approved mappings.
              {!ap242OntologyOption && (
                <span style={{ display: 'block', color: C.orange, fontWeight: 700, marginTop: '3px' }}>
                  AP242 ontology is not visible in the catalog yet. Upload/register it before semantic linking.
                </span>
              )}
            </div>
          )}
          {ontologyCatalogState.message && (
            <div style={{
              fontSize: '12px',
              color: ontologyCatalogState.stale ? C.orange : C.textSec,
              marginTop: '4px',
            }}>
              {ontologyCatalogState.message}
            </div>
          )}
          {ontologyCatalogState.lastLoadedAt && (
            <div style={{ fontSize: '12px', color: C.textMuted, marginTop: '4px' }}>
              Ontology catalog source: {ontologyCatalogState.source === 'live' ? 'live registry' : ontologyCatalogState.source === 'cache' ? 'cached catalog' : 'unavailable'}
            </div>
          )}
        </div>
        <button
          onClick={startAllImports}
          disabled={!!workflowBlockReason || workflowLoading}
          style={{
            marginLeft: 'auto',
            padding: '4px 12px',
            background: (workflowBlockReason || workflowLoading) ? C.textMuted : C.green,
            color: '#fff',
            border: 'none',
            borderRadius: '3px',
            fontSize: '12px',
            fontWeight: '700',
            cursor: (workflowBlockReason || workflowLoading) ? 'not-allowed' : 'pointer',
            opacity: (workflowBlockReason || workflowLoading) ? 0.5 : 1,
            whiteSpace: 'nowrap',
          }}
        >
          {workflowLoading ? 'Running...' : 'Start workflow'}
        </button>
      </details>
      )}

      <details style={{
        background: C.surface,
        border: `1px solid ${C.border}`,
        borderRadius: '4px',
        padding: '6px 10px',
        marginBottom: '8px',
        fontSize: '12px',
        color: C.textSec,
        lineHeight: 1.45,
      }}>
        <summary>Workflow guidance</summary>
        {getWorkflowNote({
          canRunSelectedWorkflow,
          fallbackWorkflow,
          mappingFileTypeContext,
          selectedWorkflow,
          selectedImportArtifactEntry: null,
        })}

      </details>
        {workflowBlockReason && !workflowLoading && (
          <span style={{ color: C.orange, fontWeight: '700' }}> {' '}Action needed: {workflowBlockReason}</span>
        )}

      {/* Data table */}
      <div role="region" aria-label="Import job history" tabIndex={0}
        style={{
          background: C.surface,
          border: `1px solid ${C.border}`,
          borderRadius: '6px',
          overflowX: 'auto',
          maxWidth: '100%',
        }}
      >
        {/* Table header */}
        <div style={{
          display: 'grid',
          gridTemplateColumns: 'minmax(260px, 2fr) 85px 140px 130px 150px 70px 70px 180px',
          minWidth: '1200px',
          gap: '10px',
          padding: '8px 10px',
          background: C.bg,
          borderBottom: `1px solid ${C.border}`,
          fontWeight: '600',
          fontSize: '12px',
          color: C.textPrimary,
          textTransform: 'uppercase',
          letterSpacing: '0.5px',
        }}>
          <div>File Name</div>
          <div>Size</div>
          <div>Status</div>
          <div style={{ textAlign: 'center' }}>Progress</div>
          <div>Current Stage</div>
          <div style={{ textAlign: 'center' }}>Entities</div>
          <div style={{ textAlign: 'center' }}>Rels</div>
          <div>Action</div>
        </div>

        {/* Empty state */}
        {files.length === 0 ? (
          <div style={{
            padding: '10px',
            background: C.bg,
            borderRadius: '0 0 6px 6px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: '10px',
            fontSize: '12px',
            color: C.textMuted,
          }}>
            <span>Supported: CSV, JSON, STEP, STPX, XML, XSD, XMI, OWL, RDF, TTL, Excel</span>
            <button
              onClick={() => fileInputRef.current?.click()}
              style={{
                padding: '5px 10px',
                background: C.primary,
                color: 'var(--ui-on-primary, #fff)',
                border: 'none',
                borderRadius: '3px',
                fontSize: '12px',
                fontWeight: '700',
                cursor: 'pointer',
                whiteSpace: 'nowrap',
              }}
            >
              Browse files
            </button>
          </div>
        ) : (
          <>
            {/* Table rows */}
            {workflowFiles.map(file => {
              const fileId = file.fileId;
              const status = fileStatusIndex.get(fileId) || { stage: 'upload', progress: 0 };
              const isStarted = startedFiles.has(fileId);
              const statusBadge = file.workflowId === 'ontology.create' && status.status === 'completed' && !status.error
                ? { text: status.approvalRequired ? 'Approval required' : status.committed && status.registered ? 'Published' : 'Registered source', bg: status.approvalRequired ? '#FFF3E0' : '#E8F5E9', color: status.approvalRequired ? '#935600' : C.green }
                : getStatusBadge(status.stage, status.progress, status.error, status.backendStage, status.committing, status.commitError, status.commitPhase, status);

              return (
                <div
                  key={fileId}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'minmax(260px, 2fr) 85px 140px 130px 150px 70px 70px 180px',
          minWidth: '1200px',
                    gap: '10px',
                    padding: '6px 10px',
                    borderBottom: `1px solid ${C.border}`,
                    alignItems: 'center',
                    fontSize: '12px',
                    background: status.stage === 'error' ? '#FFF5F5' : 'transparent',
                  }}
                >
                  {/* File name */}
                  <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
                    <div style={{ minWidth: 0 }}>
                      <div title={file.name} style={{
                        fontWeight: '500',
                        color: C.textPrimary,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}>
                        {file.name}
                      </div>
                      {status.fileNumber && <small>{status.fileNumber}</small>}
                      {file.schemaSetSources?.length > 1 && <details style={{fontSize:'12px',marginTop:4}}>
                        <summary>{file.schemaSetSources.length} XSD sources · one ontology</summary>
                        <ul>{file.schemaSetSources.map((name,index) => <li key={`${index}:${name}`}>{name}</li>)}</ul>
                      </details>}
                      {(status.message || file.persisted) && (
                        <div style={{
                          fontSize: '12px',
                          color: C.textSec,
                          marginTop: '2px',
                          whiteSpace: 'normal',
                          overflowWrap: 'anywhere',
                        }}>
                          {typeof status.message==='string' ? status.message.replace(/\bNeo4j\b/gi,'knowledge graph') : 'Persisted job monitor'}{!intakeChangeId && status.importChange?.request_number && <a href={`#/change-control?source=import_changes&record_source=import_changes&record=${encodeURIComponent(status.importChange.task_id)}`}> {status.importChange.request_number}</a>}{status.dataJobRunId && <a href={pipelineRunLink(status.dataJobRunId)}> View run</a>}{file.persisted && !file.fileObj && status.error ? ' Re-attach the source file to retry.' : ''}
                        </div>
                      )}
                      <details style={{ fontSize: '12px', marginTop: 4 }}>
                        <summary>Processing details</summary>
                        <div>State: {status.status || 'pending'}  /  Stage: {status.backendStage || status.stage || 'upload'}</div>
                        {status.startedAt && <div>Started: {new Date(status.startedAt).toLocaleString()}</div>}
                        {status.taskId && <div style={{ overflowWrap: 'anywhere' }}>Task: {status.taskId}</div>}
                      </details>
                    </div>
                    {file.ontologyName && (
                      <span style={{
                        fontSize: '12px',
                        fontWeight: '700',
                        padding: '2px 6px',
                        backgroundColor: C.primaryLight,
                        color: C.primaryText,
                        borderRadius: '3px',
                        whiteSpace: 'nowrap',
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '3px'
                      }}>
                        <Network size={9} strokeWidth={2.4} aria-hidden="true" /> {file.prefix}
                      </span>
                    )}
                  </div>
                  {file.sourceNamespace && (
                    <div style={{
                      gridColumn: '1 / -1',
                      marginTop: '-2px',
                      fontSize: '12px',
                      color: C.textSec,
                      fontFamily: 'monospace',
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                    }} title={file.sourceNamespace}>
                      Namespace: {file.sourceNamespace}
                    </div>
                  )}

                  {/* File size */}
                  <div style={{
                    color: C.textMuted,
                    fontSize: '12px',
                  }}>
                    {formatFileSize(file.size)}
                  </div>

                  {/* Status badge */}
                  <div style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    padding: '4px 8px',
                    background: statusBadge.bg,
                    color: statusBadge.color,
                    borderRadius: '4px',
                    fontWeight: '600',
                    fontSize: '12px',
                    whiteSpace: 'nowrap',
                  }}>
                    {statusBadge.text}
                  </div>

                  {/* Progress bar */}
                  <div style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: '6px',
                  }}>
                    <div style={{
                      flex: 1,
                      height: '6px',
                      background: C.bg,
                      borderRadius: '3px',
                      overflow: 'hidden',
                      minWidth: '50px',
                    }}>
                      <div style={{
                        width: `${status.progress}%`,
                        height: '100%',
                        background: status.stage === 'error' ? C.red : C.green,
                        transition: 'width 0.3s ease',
                      }} />
                    </div>
                    <div style={{
                      minWidth: '28px',
                      textAlign: 'right',
                      color: C.textSec,
                      fontSize: '12px',
                      fontWeight: '600',
                    }}>
                      {Math.round(status.progress)}%
                    </div>
                  </div>

                  {/* Current stage */}
                  <div style={{
                    color: C.textSec,
                    fontWeight: '500',
                    fontSize: '12px',
                  }}
                  title={status.stats?.ontology_mapping ? `Import context: ${status.stats.ontology_mapping === 'auto' ? 'Auto-detected from ' + (status.stats.mapping_type || 'file format') : status.stats.ontology_mapping}` : 'Structural import'}>
                      <div style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                        {status.governedImport && !status.committed && ['completed', 'quality_warning'].includes(status.status || status.backendStage) ? 'Publication pending' : getStageLabel(status.stage)}
                        {status.stage === 'map' && status.stats?.ontology_mapping && (
                          <span style={{ fontSize: '12px', color: C.orange, marginLeft: '4px' }}>
                            ({status.stats.ontology_mapping === 'auto' ? 'Auto' : status.stats.ontology_mapping})
                          </span>
                        )}
                        {typeof status.shaclConforms !== 'undefined' && status.shaclConforms !== null && (
                          <span style={{ fontSize: '12px', fontWeight: '700', marginLeft: '8px', color: status.shaclConforms ? C.green : C.orange }}>
                            {status.shaclConforms ? 'Ontology SHACL OK' : 'Ontology SHACL Failed'}
                          </span>
                        )}
                      </div>
                      {(status.commitPhase || status.batchProgress) && (
                        <div style={{ fontSize: '12px', color: C.textSec, marginTop: '2px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                          {[getCommitPhaseLabel(status.commitPhase), formatBatchProgress(status.batchProgress)].filter(Boolean).join('  /  ')}
                        </div>
                      )}
                  </div>

                  {/* Entities count */}
                  <div style={{
                    color: status.stats?.entities_found ? C.textPrimary : C.textMuted,
                    textAlign: 'center',
                    fontWeight: '600',
                    fontSize: '12px',
                  }}>
                    {status.stats?.entities_found !== undefined ? status.stats.entities_found : '-'}
                  </div>

                  {/* Relationships count */}
                  <div style={{
                    color: status.stats?.relationships_found ? C.textPrimary : C.textMuted,
                    textAlign: 'center',
                    fontWeight: '600',
                    fontSize: '12px',
                  }}>
                    {status.stats?.relationships_found !== undefined ? status.stats.relationships_found : '-'}
                  </div>

                  {/* Action buttons */}
                  <div style={{
                    display: 'flex',
                    gap: '6px',
                    justifyContent: 'flex-end',
                  }}>
                    {file.workflowId && file.workflowId !== selectedWorkflow && <button type="button" onClick={() => { if(isImportWorkflow(file.workflowId))setSelectedWorkflow(file.workflowId);else {const link=activityWorkspaceLink(file.workflowId);if(link)window.location.hash=link;} }}>Open {getWorkflowDisplayName(file.workflowId)}</button>}
                    {!file.fileObj && file.persisted && !status.registered && !status.outcomeUnknown && ['pending', 'failed', undefined].includes(status.status) && <label>Re-attach source<input type="file" accept={getFileExtensionFromName(file.name)} onChange={async event => {
                      const generation = fileSelectionGeneration.current;
                      const source = event.target.files?.[0];
                      event.target.value = '';
                      if (!source) return;
                      if (source.name !== file.name || (file.size && source.size !== file.size)) { setError('Select the original file with the same filename and size, or create a new upload.'); return; }
                      if (!file.sourceDigest) { setError('This older history entry has no content fingerprint. Create a new upload so the source can be verified.'); return; }
                      let digest;
                      try { digest = await fileSha256(source); } catch (failure) { setError(failure.message); return; }
                      if (!isMountedRef.current || generation !== fileSelectionGeneration.current) return;
                      if (digest !== file.sourceDigest) { setError('The selected file content differs from the original upload. Create a new upload for changed content.'); return; }
                      setFiles(previous => previous.map(item => item.fileId === fileId ? {...item, fileObj: source, persisted: false} : item));
                      setStartedFiles(previous => { const next = new Set(previous); next.delete(fileId); return next; });
                      setPipelineStatus(previous => ({...previous, [fileId]: {...previous[fileId], status:'pending', stage:'upload', progress:0, error:false, message:'Source re-attached. Review details before starting.'}}));
                      if (file.workflowId && isImportWorkflow(file.workflowId)) setSelectedWorkflow(file.workflowId);
                    }} /></label>}
                    {!isStarted && (status.stage === 'upload' || status.error) && (
                      <button
                        onClick={() => {
                          if (file.workflowId === 'document.unstructured') {
                            startDocumentPipeline(file);
                            return;
                          }
                          if (file.workflowId === 'ontology.create') {
                            if (file.pendingMetadata) {
                              setMetadataFormPrefill({
                                ontologyName: file.ontologyName || '',
                                prefix: file.prefix || '',
                                description: file.description || '',
                                generationType: file.generationType || '',
                                schemaType: file.schemaType || 'schema',
                              });
                              setPendingFileForMetadata(file.fileObj);
                              setPendingMetadataFileId(file.fileId);
                              setShowMetadataForm(true);
                              return;
                            }
                            startOntologyRegistration(file);
                            return;
                          }
                          startImport(file);
                        }}
                        disabled={!canRunSelectedWorkflow || (!file.fileObj && file.persisted)}
                        style={{
                          padding: '6px 10px',
                          background: (canRunSelectedWorkflow && (file.fileObj || !file.persisted)) ? C.primary : C.textMuted,
                          color: '#fff',
                          border: 'none',
                          borderRadius: '4px',
                          fontSize: '12px',
                          fontWeight: '600',
                          cursor: (canRunSelectedWorkflow && (file.fileObj || !file.persisted)) ? 'pointer' : 'not-allowed',
                          opacity: (canRunSelectedWorkflow && (file.fileObj || !file.persisted)) ? 1 : 0.6,
                          display: 'flex',
                          alignItems: 'center',
                          gap: '4px',
                        }}
                        title={
                          !file.fileObj && file.persisted
                            ? 'This restored entry can be monitored, but it cannot be restarted without re-attaching the source file.'
                            : file.workflowId === 'ontology.create' && file.pendingMetadata
                              ? 'Add ontology details before registration'
                            : canRunSelectedWorkflow
                              ? 'Start workflow for this file'
                              : 'Selected workflow is not connected to backend services yet'
                        }
                      >
                        <Play size={12} /> {file.workflowId === 'ontology.create' && file.pendingMetadata ? 'Details' : (status.error ? 'Retry' : 'Start')}
                      </button>
                    )}
                    {isStarted && isProcessingJob(status) && (
                      <button
                        style={{
                          padding: '6px 10px',
                          background: C.orange,
                          color: '#fff',
                          border: 'none',
                          borderRadius: '4px',
                          fontSize: '12px',
                          fontWeight: '600',
                          cursor: 'not-allowed',
                          opacity: 0.7,
                          display: 'flex',
                          alignItems: 'center',
                          gap: '4px',
                        }}
                        disabled
                      >
                        <RefreshCw size={12} /> Processing
                      </button>
                    )}
                    {status.governedImport && status.dataJobRunId && !status.error && (
                      <button
                        type="button"
                        onClick={() => { window.location.hash = `#/data-flow/${encodeURIComponent(status.dataJobRunId)}`; }}
                        style={{
                          padding: '6px 10px',
                          background: '#fff',
                          color: C.primaryText,
                          border: `1px solid ${C.primary}`,
                          borderRadius: '4px',
                          fontSize: '12px',
                          fontWeight: '600',
                          cursor: 'pointer',
                        }}
                        title={`Open durable run ${status.dataJobRunId} in Data Flow`}
                      >
                        View Data Flow
                      </button>
                    )}
                    {(isStarted || !!status.taskId)
                      && (isReadyToLoad(status) || status.commitPhase === 'error' || status.commitError)
                      && !status.error
                      && !status.committed
                      && file.workflowId !== 'ontology.create'
                      && !isCommitInFlight(status)
                      && (
                      <button
                        onClick={() => {
                          setConfirmingImport(status.taskId);
                          setPreviewsByTask(prev => ({ ...prev, [status.taskId]: null }));
                          apiClient.get(buildUrl(replaceParams(API.import.preview, { task_id: status.taskId })), { timeout: 30000 })
                            .then(r => setPreviewsByTask(prev => ({ ...prev, [status.taskId]: r.data })))
                            .catch(() => { setConfirmingImport(null); setError('Could not load the selected task preview. Retry before approving.'); });
                          // Run pre-commit check immediately when modal opens
                          setPreCheck({ loading: true });
                          apiClient.get(buildUrl(replaceParams(API.import.preCommit, { task_id: status.taskId })), { timeout: 300000 })
                            .then(r => {
                              const payload = r.data || {};
                              setPreCheck({ loading: false, ...payload });
                            })
                            .catch((err) => setPreCheck({
                              loading: false,
                              ready: false,
                              checks: { neo4j: { ok: false }, task: { ok: false } },
                              reason: err?.message || 'Pre-commit check failed.',
                            }));
                        }}
                        style={{
                          padding: '6px 10px',
                          background: C.green,
                          color: '#fff',
                          border: 'none',
                          borderRadius: '4px',
                          fontSize: '12px',
                          fontWeight: '600',
                          cursor: 'pointer',
                          display: 'flex',
                          alignItems: 'center',
                          gap: '4px',
                        }}
                        title="Review graph load in Change Control"
                      >
                        {status.commitError || status.commitPhase === 'error' ? <RotateCcw size={12} /> : <Upload size={12} />}
                        Review graph load
                      </button>
                    )}
                    {isCommitInFlight(status) && (
                      <button
                        disabled
                        style={{
                          padding: '6px 10px',
                          background: '#F57F17',
                          color: '#fff',
                          border: 'none',
                          borderRadius: '4px',
                          fontSize: '12px',
                          fontWeight: '600',
                          cursor: 'not-allowed',
                          opacity: 0.75,
                          display: 'flex',
                          alignItems: 'center',
                          gap: '4px',
                        }}
                      >
                        <Loader2 size={12} /> {getCommitPhaseLabel(status.commitPhase) ? `${getCommitPhaseLabel(status.commitPhase)}...` : 'Loading to knowledge graph...'}
                      </button>
                    )}
                    {status.taskId && !status.published && (file.workflowId || selectedWorkflow) === 'ontology.create' && importJobState(status) === 'completed' && (
                      <select
                        defaultValue=""
                        onChange={(event) => {
                          const format = event.target.value;
                          event.target.value = '';
                          if (format) downloadOntologyExport(status.taskId, format, Boolean(status.registered));
                        }}
                        title="Export generated ontology"
                        style={{
                          padding: '6px 8px',
                          border: `1px solid ${C.border}`,
                          borderRadius: '4px',
                          background: C.bg,
                          color: C.textPrimary,
                          fontSize: '12px',
                          fontWeight: 700,
                          maxWidth: '118px',
                        }}
                      >
                        <option value="">Export</option>
                        <option value="ttl">TTL</option>
                        <option value="rdf">RDF/XML</option>
                        <option value="owl">OWL/XML</option>
                        <option value="jsonld">JSON-LD</option>
                        {Boolean(status.registered) && <option value="shacl">SHACL shapes (TTL)</option>}
                      </select>
                    )}
                    {status.progress === 100 && !status.error && status.committed && (file.workflowId !== 'ontology.create' || status.registered) && (
                      <div style={{
                        padding: '6px 10px',
                        background: '#E8F5E9',
                        color: C.green,
                        borderRadius: '4px',
                        fontSize: '12px',
                        fontWeight: '600',
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: '4px',
                      }}>
                        <Check size={12} /> {file.workflowId === 'ontology.create' ? 'Published' : 'Committed'}
                      </div>
                    )}
                    <button
                      onClick={() => removeFile(fileId)}
                      style={{
                        padding: '6px 8px',
                        background: 'transparent',
                        color: C.red,
                        border: `1px solid ${C.red}`,
                        borderRadius: '4px',
                        fontSize: '12px',
                        cursor: 'pointer',
                        display: 'flex',
                        alignItems: 'center',
                        gap: '2px',
                      }}
                      title="Remove file"
                    >
                      <X size={12} />
                    </button>
                  </div>
                  {file.workflowId === 'ontology.create' && file.fileType === 'xsd' && file.fileObj && !status.registered && !ontologyRegistrationsRef.current.has(fileId) && (
                    <button type="button" style={{gridColumn:'1 / -1'}} onClick={() => {
                      const bundle = xsdFolderBundlesRef.current.get(file.fileObj);
                      setXsdDependencies(bundle?.files || []); setXsdDependencyPaths(bundle?.paths || '');
                      setDependencyTarget(file);
                    }}>Resolve XSD dependencies</button>
                  )}
                  {status.importChange?.submitted && <div style={{ gridColumn: '1 / -1' }}>
                    <NativeChangeActions previewId={status.importChange.task_id} kind="import_changes" compact
                      schemaImport={Boolean(status.importChange.schema)} governedImport={Boolean(status.importChange.governed)}
                      documentImport={Boolean(status.importChange.document)}
                      onChanged={result => {
                        if (status.importChange.document && result.receipt?.status === 'completed') {
                          setPipelineStatus(previous => ({ ...previous, [fileId]: { ...previous[fileId],
                            status: 'completed', stage: 'verify', message: 'Document evidence retained' } }));
                        }
                        const ontologyId = result.receipt?.ontology_id;
                        if (ontologyId) {
                          setPipelineStatus(previous => ({ ...previous, [fileId]: { ...previous[fileId], ontologyId, registered: true, message: 'Ontology registered' } }));
                          window.dispatchEvent(new CustomEvent('eif:ontologies-changed'));
                        }
                      }} />
                  </div>}
                  {file.workflowId === 'ontology.create' && status.registered && (status.ontologyId || status.taskId) && !(file.fileType === 'xsd' && file.generationType === 'as_is') && (
                    <details open={Boolean(publicationPanels[fileId])} style={{ gridColumn: '1 / -1', marginTop: 8 }} onToggle={event => {
                      const open = event.currentTarget.open;
                      setPublicationPanels(previous => ({ ...previous, [fileId]: open }));
                    }}>
                      <summary>Graph publication</summary>
                      {publicationPanels[fileId] && <OntologyPublicationPanel fromWorkflow ontologyId={status.ontologyId || file.ontologyId || status.taskId} onPublished={receipt => {
                        setPipelineStatus(previous => ({ ...previous, [fileId]: {
                          ...previous[fileId], approvalRequired: false, published: true, committed: true,
                          message: `Ontology '${file.ontologyName}' published to knowledge graph`,
                          stats: { entities_found: receipt.resources, relationships_found: receipt.relationships },
                        } }));
                      }} />}
                    </details>
                  )}
                </div>
              );
            })}

            {/* Bulk actions footer */}
            {workflowFiles.length > 0 && (
              <div style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                padding: '6px 10px',
                background: C.bg,
                borderTop: `1px solid ${C.border}`,
                fontSize: '12px',
              }}>
                <div style={{ color: C.textMuted }}>
                  {workflowFiles.length} file{workflowFiles.length !== 1 ? 's' : ''} in this workflow
                </div>
                <button type="button" onClick={() => {
                  const removable = workflowFiles.filter(file => {
                    const status = pipelineStatus[file.fileId] || {};
                    return !status.outcomeUnknown && (['completed', 'failed', 'cancelled', 'canceled'].includes(status.status) || status.stage === 'error');
                  });
                  removable.forEach(file => removeFile(file.fileId));
                }}>Clear finished/failed history</button>
                <button
                  onClick={startAllImports}
                  disabled={pendingFileCount === 0 || !canRunSelectedWorkflow}
                  style={{
                    padding: '4px 10px',
                    background: (pendingFileCount === 0 || !canRunSelectedWorkflow) ? C.textMuted : C.green,
                    color: '#fff',
                    border: 'none',
                    borderRadius: '3px',
                    fontSize: '12px',
                    fontWeight: '600',
                    cursor: (pendingFileCount === 0 || !canRunSelectedWorkflow) ? 'not-allowed' : 'pointer',
                    opacity: (pendingFileCount === 0 || !canRunSelectedWorkflow) ? 0.5 : 1,
                  }}>
                  Run all
                </button>
              </div>
            )}
          </>
        )}
      </div>

      {/* Preview Modal */}
      </div>
      )}

      <ImportLoadReview confirmingImport={confirmingImport} previewData={previewData} setConfirmingImport={setConfirmingImport} preCheck={preCheck} commitImport={commitImport} />
    </div>
  );
}
