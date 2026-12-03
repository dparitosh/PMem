import GraphLegend from './GraphLegend';
import { graphStateOf, approvalLabel } from '../../utils/ontologyRegistry';
import React from 'react';
import {
  Database,
  Globe,
  Loader2,
  MessageSquare,
  Network,
  RefreshCcw,
  Search,
  Settings,
  Workflow,
  X,
} from 'lucide-react';

const VIEW_MODES = [
  { id: 'full', label: 'Full Graph', caption: 'Overview', Icon: Globe },
  { id: 'ontology', label: 'Ontology Schema', caption: 'Ontology', Icon: Workflow },
  { id: 'architecture', label: 'Architecture Process', caption: 'Processes', Icon: Workflow },
  { id: 'individual', label: 'Contextual Instances', caption: 'Instances', Icon: Network },
];

function GraphFilters({
  theme,
  graphViewMode,
  selectedOntology,
  searchInput,
  onSearchInputChange,
  onSearchSubmit,
  searchLoading,
  onOpenFullGraph,
  onOpenOntologyGraph,
  onOpenArchitectureGraph,
  onOpenContextualGraph,
  ontologyLoading,
  ontologyError,
  ontologyOptions = [],
  onSelectedOntologyChange,
  selectedStepPart,
  stepPartsLoading,
  stepPartsError,
  stepParts = [],
  onSelectedStepPartChange,
  isLayoutSwitching,
  ontologyGraphMessage,
  ontologySliceSummary,
  getRelationshipVisual,
  graphSearchActive,
  onReset,
  showChat,
  onToggleChat,
}) {

  const viewModeState = {
    full: graphViewMode === 'ontology' && selectedOntology === 'ALL',
    ontology: graphViewMode === 'ontology' && selectedOntology !== 'ALL' && selectedOntology !== 'archimate',
    architecture: graphViewMode === 'ontology' && selectedOntology === 'archimate',
    individual: graphViewMode === 'individual',
  };
  const trimmedSearch = String(searchInput || '').trim();
  const showClearSearch = Boolean(trimmedSearch || graphSearchActive);

  return (
    <div
      className="graph-toolbar"
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: '6px',
        alignItems: 'center',
        padding: '6px 10px',
        background: theme.surface,
        border: `1px solid ${theme.border}`,
        borderRadius: '8px',
        boxShadow: '0 6px 18px rgba(15, 23, 42, 0.08)',
        zIndex: 1500,
        position: 'relative',
        flex: '0 0 auto',
        pointerEvents: 'auto',
      }}
    >
      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4, border: `1px solid ${theme.borderStrong}`, borderRadius: 6, padding: 2, background: theme.surfaceMuted, maxWidth: '100%', flexWrap: 'wrap' }}>
        {VIEW_MODES.map((mode) => (
          <button
            key={mode.id}
            type="button"
            title={mode.label}
            aria-label={mode.label}
            aria-pressed={viewModeState[mode.id]}
            onClick={() => {
              if (mode.id === 'full') return onOpenFullGraph?.();
              if (mode.id === 'architecture') return onOpenArchitectureGraph?.();
              if (mode.id === 'individual') return onOpenContextualGraph?.();
              return onOpenOntologyGraph?.();
            }}
            style={{
              gap: 6,
              height: 34,
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              border: 'none',
              borderRadius: 6,
              background: viewModeState[mode.id] ? theme.primary : 'transparent',
              color: viewModeState[mode.id] ? 'var(--ui-on-primary, #fff)' : theme.inkSoft,
              cursor: 'pointer',
              padding: '0 8px',
              fontWeight: 800,
              lineHeight: 1.2,
              overflow: 'hidden',
            }}
          >
            <mode.Icon
              size={16}
              strokeWidth={2.8}
              color={viewModeState[mode.id] ? 'var(--ui-on-primary, #fff)' : theme.inkSoft}
              className="graph-toolbar-icon"
              style={{ display: 'block', flex: '0 0 auto' }}
            />
            <span>{mode.caption}</span>
          </button>
        ))}
      </div>

      <div style={{ display: 'flex', alignItems: 'center', gap: '6px', position: 'relative', flexWrap: 'wrap' }}>
        <Search size={17} color={theme.inkSoft} strokeWidth={2.4} aria-hidden="true" />
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const currentValue = event.currentTarget.querySelector('input')?.value ?? searchInput;
            onSearchSubmit?.(currentValue);
          }}
          style={{ display: 'flex', alignItems: 'center', gap: '6px', position: 'relative' }}
        >
          <input
            type="text"
            aria-label="Search graph"
            placeholder="Search nodes, relationships, keys or values..."
            title="Search the selected graph scope by node, relationship, property name or value"
            maxLength={500}
            value={searchInput}
            style={{
              padding: '6px 10px',
              borderRadius: '6px',
              border: `1px solid ${theme.borderStrong}`,
              minWidth: '190px',
              fontSize: '13px',
              fontWeight: 500,
              lineHeight: 1.2,
              background: theme.surface,
              color: theme.ink,
            }}
            onChange={(event) => onSearchInputChange?.(event.target.value)}
            onFocus={(event) => {
              event.target.style.borderColor = theme.primary;
              event.target.style.boxShadow = '0 0 0 2px rgba(31,61,99,0.12)';
            }}
            onBlur={(event) => {
              event.target.style.borderColor = theme.borderStrong;
              event.target.style.boxShadow = 'none';
            }}
          />
          <button
            type="button"
            onClick={(event) => {
              const currentValue = event.currentTarget.form?.querySelector('input')?.value ?? searchInput;
              onSearchSubmit?.(currentValue);
            }}
            disabled={searchLoading}
            style={{
              height: 30,
              padding: '0 12px',
              border: 'none',
              borderRadius: 6,
              background: theme.primary,
              color: 'var(--ui-on-primary, #fff)',
              fontSize: 12,
              fontWeight: 700,
              cursor: searchLoading ? 'not-allowed' : 'pointer',
              flex: '0 0 auto',
              opacity: searchLoading ? 0.72 : 1,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 6,
            }}
          >
            {searchLoading && <Loader2 size={13} className="spinner" />}
            Search
          </button>
          {showClearSearch && (
            <button
              type="button"
              title="Clear search"
              aria-label="Clear search"
              onClick={() => {
                onSearchInputChange?.('');
                onSearchSubmit?.('');
              }}
              style={{
                width: 30,
                height: 30,
                border: `1px solid ${theme.borderStrong}`,
                borderRadius: 6,
                background: theme.surface,
                color: theme.inkSoft,
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                cursor: 'pointer',
                padding: 0,
              }}
            >
              <X size={14} strokeWidth={2.4} />
            </button>
          )}
        </form>

      </div>

      {graphViewMode === 'ontology' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <Database size={15} color={theme.inkSoft} strokeWidth={2.4} aria-hidden="true" />
          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
            <select
              aria-label="Select an ontology"
              value={selectedOntology}
              onChange={(event) => onSelectedOntologyChange?.(event.target.value)}
              disabled={ontologyLoading || !!ontologyError}
              style={{
                padding: '6px 10px',
                borderRadius: '6px',
                border: ontologyError ? '1px solid #D32F2F' : `1px solid ${theme.borderStrong}`,
                backgroundColor: theme.surface,
                color: theme.ink,
                cursor: ontologyLoading || ontologyError ? 'not-allowed' : 'pointer',
                fontSize: '13px',
                fontWeight: 600,
                minWidth: '200px',
                transition: 'all .2s ease',
                opacity: ontologyLoading || ontologyError ? 0.6 : 1,
              }}
              title={ontologyError ? ontologyError : 'Select an ontology'}
            >
              <option value="ALL" style={{ color: '#333', fontWeight: 600 }}>Overview Graph (all loaded data)</option>
              <option value="archimate" style={{ color: '#333', fontWeight: 600 }}>[archimate] ArchiMate process model</option>
              {ontologyOptions.filter((option) => option.value !== 'ALL' && option.value !== 'archimate' && (option.approval_status === 'approved' || option.value === selectedOntology)).map((option, index) => (
                <option key={option.value || `ontology-opt-${index}`} value={option.value} style={{ color: '#333' }} title={graphStateOf(option).label.replace(/^ · /, '') || 'In graph'}>
                  {option.prefix ? `[${option.prefix}] ` : ''}{option.label}{option.approval_status !== undefined ? ` · ${approvalLabel(option.approval_status)}` : ''}
                </option>
              ))}
            </select>
            {ontologyError && <span style={{ fontSize: '12px', color: '#D32F2F' }}>Warning: {ontologyError}</span>}
          </div>
        </div>
      )}

      {graphViewMode === 'ontology' && selectedOntology === 'step' && (
        <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <Settings size={15} color={theme.inkSoft} strokeWidth={2.4} aria-hidden="true" />
          <div style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
            <select
              aria-label="Filter STEP data by part"
              value={selectedStepPart}
              onChange={(event) => onSelectedStepPartChange?.(event.target.value)}
              disabled={stepPartsLoading || ontologyLoading || !!stepPartsError}
              style={{
                padding: '6px 10px',
                borderRadius: '6px',
                border: stepPartsError ? '1px solid #D32F2F' : '1px solid #cfd6dc',
                backgroundColor: '#fff',
                color: '#333',
                cursor: stepPartsLoading || ontologyLoading || stepPartsError ? 'not-allowed' : 'pointer',
                fontSize: '13px',
                fontWeight: 500,
                minWidth: '200px',
                maxWidth: '320px',
                transition: 'all .2s ease',
                opacity: stepPartsLoading || ontologyLoading || stepPartsError ? 0.6 : 1,
              }}
              title={stepPartsError ? stepPartsError : 'Filter STEP data by part'}
            >
              <option key="ALL" value="ALL" style={{ color: '#333' }}>
                All Parts{stepParts.length > 0 ? ` (${stepParts.length})` : ''}
              </option>
              {stepParts.map((part) => (
                <option key={part} value={part} style={{ color: '#333' }}>
                  {part.replace(/_/g, ' ')}
                </option>
              ))}
            </select>
            {stepPartsError && <span style={{ fontSize: '12px', color: '#D32F2F' }}>Warning: {stepPartsError}</span>}
          </div>
        </div>
      )}

      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 6,
          fontSize: 13,
          color: theme.primary,
          minWidth: 148,
          visibility: (searchLoading || isLayoutSwitching || ontologyLoading) ? 'visible' : 'hidden',
        }}
      >
        <Loader2 size={14} className="spinner" />
        {searchLoading ? 'Searching...' : ontologyLoading ? 'Loading ontology...' : 'Switching layout...'}
      </div>

      {ontologyGraphMessage && (
        <div style={{ fontSize: 12, color: '#8a5a00', background: '#fff8e1', border: '1px solid #ffe082', borderRadius: 5, padding: '5px 8px' }}>
          {ontologyGraphMessage}
        </div>
      )}

      <GraphLegend theme={theme} ontologySliceSummary={ontologySliceSummary} getRelationshipVisual={getRelationshipVisual} reserveSpace={graphViewMode === 'ontology'} />

      <button
        type="button"
        onClick={onReset}
        title="Reset graph"
        style={{ padding: '5px 10px', border: 'none', borderRadius: '6px', backgroundColor: theme.primary, color: 'var(--ui-on-primary, #fff)', fontSize: '12px', fontWeight: 700, cursor: 'pointer', transition: 'all .2s ease', opacity: (graphSearchActive || selectedOntology !== 'ALL' || graphViewMode !== 'ontology') ? 1 : 0.78, display: 'inline-flex', alignItems: 'center', gap: 6 }}
      >
        <RefreshCcw size={13} strokeWidth={2.4} />
        Reset
      </button>
      <button
        type="button"
        onClick={onToggleChat}
        style={{ padding: '5px 10px', border: 'none', borderRadius: '6px', backgroundColor: theme.primary, color: 'var(--ui-on-primary, #fff)', fontSize: '12px', fontWeight: 700, cursor: 'pointer', transition: 'all .2s ease', display: 'inline-flex', alignItems: 'center', gap: 6 }}
        title={showChat ? 'Hide chat assistant' : 'Show chat assistant'}
      >
        <MessageSquare size={13} strokeWidth={2.4} />
        {showChat ? 'Hide Chat' : 'Show Chat'}
      </button>
    </div>
  );
}

export default GraphFilters;
