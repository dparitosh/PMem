import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Database, Network, RefreshCw } from 'lucide-react';
import { UI_COLORS as C } from '../styles/uiTokens';

export function prefixFromNamespace(root, namespace) {
  if (!namespace) return '';
  let local;
  try {
    const uri = new URL(namespace.trim().replace(/[#/]+$/, ''));
    local = uri.hash.slice(1) || uri.pathname.replace(/\/+$/, '').split('/').at(-1) || uri.hostname;
    if (uri.protocol === 'urn:') local = local.split(':').at(-1);
  } catch (_) { local = namespace.trim().replace(/[#/]+$/, '').split(/[#/]/).at(-1); }
  let prefix = (local || '').toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '');
  if (prefix && !/^[a-z]/.test(prefix)) prefix = 'ns_' + prefix;
  return prefix.slice(0, 50);
}

const getGenerationOptionsForFileType = (fileType) => {
  if (fileType === 'xsd') {
    return [
      { value: 'shacl', label: 'SHACL (RDF Shapes) - Recommended for XSD' },
      { value: 'owl', label: 'OWL (Web Ontology Language)' },
      { value: 'both', label: 'Both SHACL and OWL' },
      { value: 'as_is', label: 'Register source XSD - no conversion or graph publication' }
    ];
  }
  if (fileType === 'exp' || fileType === 'express') return [{ value: 'owl', label: 'OWL (Web Ontology Language)' }];
  if (fileType === 'xmi' || fileType === 'mdxml') {
    return [
      { value: 'owl', label: 'OWL (Web Ontology Language) - Recommended for XMI/MagicDraw' },
      { value: 'shacl', label: 'SHACL (RDF Shapes)' },
      { value: 'both', label: 'Both OWL and SHACL' }
    ];
  }
  if (['owl', 'rdf', 'ttl'].includes(fileType)) {
    return [
      { value: 'as_is', label: 'As Is (register ontology directly without conversion)' },
    ];
  }

  return [];
};

/**
 * OntologyMetadataForm
 * 
 * Captures ontology metadata before upload:
 * - Ontology Name (customizable label)
 * - Prefix (customizable label)
 * - File Type & Generation Target
 * - Description
 */
export default function OntologyMetadataForm({
  onSubmit,
  onCancel,
  selectedFile,
  sourceFormat = null,
  isLoading = false,
  initialValues = null,
  publicationMode = false,
  formTitle = 'Ontology Metadata',
  ontologyNamePlaceholder = 'e.g., Product Model',
  prefixPlaceholder = 'Automatic from source namespace'
}) {
  const [formData, setFormData] = useState({
    ontologyName: initialValues?.ontologyName || '',
    prefix: initialValues?.prefix || '',
    description: initialValues?.description || '',
    generationType: initialValues?.generationType || '',
    schemaType: initialValues?.schemaType || 'schema',
  });

  const [validationErrors, setValidationErrors] = useState({});
  const [sourceNamespace, setSourceNamespace] = useState('');
  const prefixEdited = useRef(Boolean(initialValues?.prefix));
  const nameEdited = useRef(Boolean(initialValues?.ontologyName));
  // Defaults from the file name are offered on load; the user can keep or change them.
  useEffect(() => {
    if (!selectedFile) return;
    const base = selectedFile.name.replace(/\.[^.]+$/, '');
    const readable = base.replace(/[_-]+/g, ' ').trim();
    const defaultPrefix = base.toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '');
    setFormData(previous => ({
      ...previous,
      ontologyName: nameEdited.current ? previous.ontologyName : readable,
      prefix: prefixEdited.current ? previous.prefix : (/^[a-z]/.test(defaultPrefix) ? defaultPrefix.slice(0, 50) : ''),
    }));
  }, [selectedFile]);
  useEffect(() => {
    let active = true;
    setSourceNamespace('');
    if (!selectedFile || !selectedFile.name.toLowerCase().endsWith('.xsd')) return undefined;
    const text = typeof selectedFile.text === 'function' ? selectedFile.text() : new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(new Error('Cannot read source schema'));
      reader.readAsText(selectedFile);
    });
    text.then(value => {
      const document = new DOMParser().parseFromString(value, 'application/xml');
      const root = document.documentElement;
      if (active && !document.querySelector('parsererror') && root.namespaceURI === 'http://www.w3.org/2001/XMLSchema' && root.localName === 'schema') {
        const namespace = root.getAttribute('targetNamespace') || '';
        setSourceNamespace(namespace);
        if (!prefixEdited.current) setFormData(previous => ({ ...previous, prefix: prefixFromNamespace(root, namespace) }));
      }
    }).catch(() => { if (active) setSourceNamespace(''); });
    return () => { active = false; };
  }, [selectedFile]);

  // Determine file type from selected file
  const getFileType = () => {
    if (!selectedFile) return null;
    if (sourceFormat === 'xmi') return 'xmi';
    const ext = selectedFile.name.split('.').pop().toLowerCase();
    return ext;
  };

  // Check if generation options are empty due to unrecognized file type
  const fileType = getFileType();
  const generationOptions = useMemo(() => {
    const options = getGenerationOptionsForFileType(fileType);
    return publicationMode ? options.filter(option => ['owl', 'as_is'].includes(option.value)) : options;
  }, [fileType, publicationMode]);
  const showFileTypeError = fileType && generationOptions.length === 0;

  useEffect(() => {
    if (!generationOptions.some(option => option.value === formData.generationType) && generationOptions.length > 0) {
      setFormData(prev => ({
        ...prev,
        generationType: generationOptions[0].value,
      }));
    }
  }, [fileType, generationOptions, formData.generationType]);

  const validateForm = () => {
    const errors = {};
    
    if (!formData.ontologyName.trim()) {
      errors.ontologyName = 'Ontology name is required';
    }
    
    if (formData.prefix.trim() && !/^[a-z][a-z0-9_]{0,49}$/.test(formData.prefix.trim())) {
      errors.prefix = 'Prefix must start with a lowercase letter and contain only lowercase letters, numbers, or underscores';
    }
    
    if (!generationOptions.some(option => option.value === formData.generationType)) {
      errors.generationType = 'Please select generation type';
    }
    
    setValidationErrors(errors);
    return Object.keys(errors).length === 0;
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    
    if (!validateForm()) {
      return;
    }
    
    const fileType = getFileType();
    const normalizedFileType = fileType === 'mdxml' ? 'xmi' : fileType;
    
    onSubmit({
      ...formData,
      prefix: formData.prefix.trim(),
      fileType: normalizedFileType,
      selectedFile: selectedFile,
      schemaType: formData.schemaType || 'schema'
    });
  };

  return (
    <div style={{
      position: 'fixed',
      top: 0,
      left: 0,
      right: 0,
      bottom: 0,
      backgroundColor: 'rgba(0,0,0,0.5)',
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      zIndex: 9999,
      padding: '20px',
      overflow: 'auto'
    }}>
      <div style={{
        backgroundColor: C.surface,
        borderRadius: '8px',
        maxWidth: '600px',
        width: '100%',
        maxHeight: '90vh',
        boxShadow: '0 10px 40px rgba(0,0,0,0.2)',
        overflow: 'auto',
        margin: 'auto'
      }}>
        {/* Header */}
        <div style={{
          background: C.primary,
          color: 'var(--ui-on-primary, #fff)',
          padding: '20px',
          fontWeight: 700,
          fontSize: '16px',
          display: 'flex',
          alignItems: 'center',
          gap: '8px',
        }}>
          <Network size={14} strokeWidth={2.4} aria-hidden="true" /> {formTitle}
        </div>

        {/* Form */}
        <form onSubmit={handleSubmit} style={{ padding: '24px' }}>
          {/* File Info */}
          <div style={{
            padding: '12px',
            backgroundColor: C.primaryLight,
            borderRadius: '4px',
            marginBottom: '24px',
            fontSize: '12px'
          }}>
            <div><strong>File:</strong> {selectedFile?.name}</div>
            <div><strong>Type:</strong> {fileType?.toUpperCase()}</div>
            <div><strong>Size:</strong> {(selectedFile?.size / 1024).toFixed(2)} KB</div>
          </div>

          {/* Ontology Name */}
          <div style={{ marginBottom: '20px' }}>
            <label htmlFor="ontology-name-input" style={{
              display: 'block',
              marginBottom: '6px',
              fontWeight: 700,
              fontSize: '13px',
              color: C.primaryText
            }}>
              Ontology Name *
            </label>
            <input
              id="ontology-name-input"
              type="text"
              placeholder={ontologyNamePlaceholder}
              value={formData.ontologyName}
              onChange={(e) => { nameEdited.current = true; setFormData({ ...formData, ontologyName: e.target.value }); }}
              style={{
                width: '100%',
                padding: '10px 12px',
                border: `1px solid ${validationErrors.ontologyName ? C.red : C.borderDark}`,
                borderRadius: '4px',
                fontSize: '13px',
                boxSizing: 'border-box'
              }}
            />
            {validationErrors.ontologyName && (
              <div style={{ color: C.red, fontSize: '12px', marginTop: '4px' }}>
                {validationErrors.ontologyName}
              </div>
            )}
            <div style={{
              fontSize: '12px',
              color: C.textMuted,
              marginTop: '4px'
            }}>
              User-friendly name for this ontology
            </div>
          </div>

          {/* Prefix */}
          <div style={{ marginBottom: '20px' }}>
            <label htmlFor="ontology-prefix-input" style={{
              display: 'block',
              marginBottom: '6px',
              fontWeight: 700,
              fontSize: '13px',
              color: C.primaryText
            }}>
              Namespace Prefix (optional)
            </label>
            <input
              id="ontology-prefix-input"
              type="text"
              placeholder={prefixPlaceholder}
              value={formData.prefix}
              onChange={(e) => { prefixEdited.current = true; setFormData({ ...formData, prefix: e.target.value.toLowerCase() }); }}
              style={{
                width: '100%',
                padding: '10px 12px',
                border: `1px solid ${validationErrors.prefix ? C.red : C.borderDark}`,
                borderRadius: '4px',
                fontSize: '13px',
                boxSizing: 'border-box',
                fontFamily: 'monospace'
              }}
            />
            {validationErrors.prefix && (
              <div style={{ color: C.red, fontSize: '12px', marginTop: '4px' }}>
                {validationErrors.prefix}
              </div>
            )}
            <div style={{
              fontSize: '12px',
              color: C.textMuted,
              marginTop: '4px'
            }}>
              {formData.prefix ? `Display alias: ${formData.prefix}:Entity. Source IRIs are preserved.` : 'Automatic: resolved from the source namespace during registration. You may leave this blank.'}
            </div>
          </div>
          {fileType === 'xsd' && <div style={{ marginBottom: '20px' }}>
            <label htmlFor="ontology-namespace-input">Source namespace (from XSD)</label>
            <input id="ontology-namespace-input" type="text" readOnly value={sourceNamespace}
              placeholder="No targetNamespace declared" style={{ width: '100%', padding: '10px 12px', boxSizing: 'border-box', fontFamily: 'monospace' }} />
            <p>The prefix is a display alias. Source namespace IRIs and imported extension namespaces are preserved.</p>
          </div>}

          {/* Generation Type */}
          <div style={{ marginBottom: '20px' }}>
            <label htmlFor="ontology-generation-select" style={{
              display: 'block',
              marginBottom: '6px',
              fontWeight: 700,
              fontSize: '13px',
              color: C.primaryText
            }}>
              Generate As * {fileType === 'xsd' && <span style={{ fontSize: '12px', color: C.green }}>{publicationMode ? 'OWL for ontology publication' : 'SHACL for shape validation; OWL for ontology generation'}</span>} {fileType === 'xmi' && <span style={{ fontSize: '12px', color: C.green }}>OWL recommended</span>}
            </label>
            {showFileTypeError && (
              <div style={{ color: C.red, fontSize: '12px', marginBottom: '8px', padding: '8px', background: '#FFE5E5', border: `1px solid ${C.red}`, borderRadius: '4px' }}>
                <AlertTriangle size={12} style={{ verticalAlign: 'text-bottom', marginRight: '4px' }} aria-hidden="true" />
                File type ".{fileType}" is not recognized. Supported types: .xsd, .xmi, .owl, .rdf, .ttl
              </div>
            )}
            <select
              id="ontology-generation-select"
              value={formData.generationType}
              onChange={(e) => setFormData({ ...formData, generationType: e.target.value })}
              disabled={showFileTypeError}
              style={{
                width: '100%',
                padding: '10px 12px',
                border: `1px solid ${validationErrors.generationType || showFileTypeError ? C.red : C.borderDark}`,
                borderRadius: '4px',
                fontSize: '13px',
                boxSizing: 'border-box',
                opacity: showFileTypeError ? 0.6 : 1,
                cursor: showFileTypeError ? 'not-allowed' : 'pointer'
              }}
            >
              <option key="default-format" value="">{showFileTypeError ? '-- File type not supported --' : '-- Select Format --'}</option>
              {generationOptions.map(opt => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
            {validationErrors.generationType && (
              <div style={{ color: C.red, fontSize: '12px', marginTop: '4px' }}>
                {validationErrors.generationType}
              </div>
            )}
          </div>

          {/* File Classification */}
          <div style={{ marginBottom: '20px' }}>
            <fieldset style={{
              border: `1px solid ${C.borderDark}`,
              padding: '15px',
              borderRadius: '4px',
              margin: 0
            }}>
              <legend style={{
                fontSize: '13px',
                fontWeight: 700,
                color: C.primaryText,
                marginLeft: '-6px',
                paddingLeft: '6px'
              }}>
                File Classification *
              </legend>
              <div style={{ marginBottom: '12px' }}>
                <label style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  cursor: 'pointer',
                  marginBottom: '0'
                }}>
                  <input
                    type="radio"
                    name="schemaType"
                    value="schema"
                    checked={formData.schemaType === 'schema'}
                    onChange={(e) => setFormData({ ...formData, schemaType: e.target.value })}
                    style={{ marginRight: '8px', marginTop: '2px', cursor: 'pointer' }}
                  />
                  <div>
                    <strong style={{ color: C.primaryText }}>Schema/Ontology</strong>
                    <br/>
                    <span style={{ fontSize: '12px', color: C.textMuted }}>
                      For metadata and standards files (e.g., OMG SysML profile, reference ontologies)
                    </span>
                  </div>
                </label>
              </div>
              <div>
                <label style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  cursor: 'pointer'
                }}>
                  <input
                    type="radio"
                    name="schemaType"
                    value="instance"
                    checked={formData.schemaType === 'instance'}
                    onChange={(e) => setFormData({ ...formData, schemaType: e.target.value })}
                    style={{ marginRight: '8px', marginTop: '2px', cursor: 'pointer' }}
                  />
                  <div>
                    <strong style={{ color: C.primaryText }}>Instance/Model Data</strong>
                    <br/>
                    <span style={{ fontSize: '12px', color: C.textMuted }}>
                      For concrete implementations (e.g., MBSE models, product data)
                    </span>
                  </div>
                </label>
              </div>
            </fieldset>
          </div>

          {/* Description */}
          <div style={{ marginBottom: '20px' }}>
            <label htmlFor="ontology-description-input" style={{
              display: 'block',
              marginBottom: '6px',
              fontWeight: 700,
              fontSize: '13px',
              color: C.primaryText
            }}>
              Description
            </label>
            <textarea
              id="ontology-description-input"
              placeholder="Optional description for this ontology..."
              value={formData.description}
              onChange={(e) => setFormData({ ...formData, description: e.target.value })}
              style={{
                width: '100%',
                padding: '10px 12px',
                border: `1px solid ${C.borderDark}`,
                borderRadius: '4px',
                fontSize: '13px',
                boxSizing: 'border-box',
                minHeight: '80px',
                fontFamily: 'inherit',
                resize: 'vertical'
              }}
            />
          </div>

          {/* Info Box */}
          <div style={{
            padding: '12px',
            backgroundColor: C.bg,
            borderRadius: '4px',
            marginBottom: '20px',
            fontSize: '12px',
            lineHeight: '1.5',
            color: C.textMuted,
            borderLeft: `3px solid ${C.primary}`
          }}>
            <strong style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
              <Database size={12} aria-hidden="true" /> File will be saved to:
            </strong>
            <div style={{ fontFamily: 'monospace', marginTop: '4px' }}>
              ontology_uploads/{formData.prefix || 'prefix'}_{'{timestamp}'}
            </div>
            <div style={{ marginTop: '8px' }}>
              <strong style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}>
                <RefreshCw size={12} aria-hidden="true" /> For future reuse:
              </strong> Files stored with metadata for easy access
            </div>
          </div>

          {/* Buttons */}
          <div style={{
            display: 'flex',
            gap: '12px',
            justifyContent: 'flex-end'
          }}>
            <button
              type="button"
              onClick={onCancel}
              disabled={isLoading}
              style={{
                padding: '10px 24px',
                border: `1px solid ${C.border}`,
                borderRadius: '4px',
                background: C.surface,
                color: C.textPrimary,
                fontSize: '13px',
                fontWeight: 700,
                cursor: isLoading ? 'not-allowed' : 'pointer',
                opacity: isLoading ? 0.5 : 1
              }}
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={isLoading}
              style={{
                padding: '10px 24px',
                border: 'none',
                borderRadius: '4px',
                background: C.primary,
                color: 'var(--ui-on-primary, #fff)',
                fontSize: '13px',
                fontWeight: 700,
                cursor: isLoading ? 'not-allowed' : 'pointer',
                opacity: isLoading ? 0.7 : 1
              }}
            >
              {isLoading ? 'Processing...' : 'Upload and Parse'}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
