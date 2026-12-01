import React, { useEffect, useRef, useState } from 'react';
import { BRAND } from '../brand';
import {
  IxApplication,
  IxApplicationHeader,
  IxAvatar,
  IxBadge,
  IxButton,
  IxContent,
  IxContentHeader,
  IxMenu,
  IxMenuCategory,
  IxMenuItem,
} from '@siemens/ix-react';
import { prefetchPage } from './pageRegistry';
import { navigationItems, navigationGroups, pageAliases, pageLabel } from './navigation';
import { getServiceAuthToken, wasBrowserSessionExpired } from '../services/serviceAuth';
import WorkspaceBreadcrumbs from './WorkspaceBreadcrumbs';
import RunRecoveryNotice from './RunRecoveryNotice';
import { verifyStoredAccess, ACCESS_VERIFICATION_MS } from '../services/readAccessVerification';
import './AppShell.css';

const THEME_STORAGE_KEY = 'depo.colorSchema';
const EXPIRED_ACCESS_MESSAGE = 'API session expired. Use Reconnect access to restore registered scopes.';

function initialColorSchema() {
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === 'dark' || stored === 'light') return stored;
  } catch (_error) { /* restricted browser storage */ }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

// Matches the official Siemens IX React starter frame while keeping Engineering Intelligence Fabric
// feature pages and their API integrations independent from the shell.
export default function AppShell({
  activePage,
  onPageChange,
  onHome,
  showChat,
  onToggleChat,
  serviceStatus = 'checking',
  rightDrawer,
  onServiceAuthChange,
  children,
}) {
  const [chatExpanded, setChatExpanded] = useState(false);
  const [colorSchema, setColorSchema] = useState(initialColorSchema);
  const [apiAccessConfigured, setApiAccessConfigured] = useState(() => Boolean(getServiceAuthToken()));
  const [verifyingAccess, setVerifyingAccess] = useState(false);
  const [accessState, setAccessState] = useState('unverified');
  const [accessRevision, setAccessRevision] = useState(0);
  const [routeHash,setRouteHash]=useState(()=>window.location.hash);
  useEffect(()=>{
    const update=()=>setRouteHash(window.location.hash);
    update();window.addEventListener('hashchange',update);window.addEventListener('popstate',update);
    return()=>{window.removeEventListener('hashchange',update);window.removeEventListener('popstate',update);};
  },[activePage]);
  const [accessDetail, setAccessDetail] = useState('');
  const [accessMessage, setAccessMessage] = useState(() => wasBrowserSessionExpired() ? EXPIRED_ACCESS_MESSAGE : '');
  const accessRequest = useRef(null);
  const previousPage = useRef(activePage);
  useEffect(()=>{
    if(previousPage.current===activePage)return;
    previousPage.current=activePage;
    const main=document.getElementById('main-content');
    main?.focus?.({preventScroll:true});
    const body=main?.querySelector('.depo-ix-page__body');
    if(body)body.scrollTop=0;
  },[activePage]);
  useEffect(() => () => { accessRequest.current?.abort(); accessRequest.current = null; }, []);
  const openAccess = () => {
    try { sessionStorage.setItem('depo:admin-tab', 'access'); } catch {}
    window.dispatchEvent(new CustomEvent('depo:admin-section', { detail: 'access' }));
    onPageChange('admin');
  };
  const revalidateAccess = async ({ interactive = true } = {}) => {
    if (accessRequest.current) return;
    const controller = new AbortController(); accessRequest.current = controller;
    const timeout = setTimeout(() => controller.abort(), ACCESS_VERIFICATION_MS);
    setVerifyingAccess(true); setAccessMessage('Checking stored API access…');
    try {
      const result = await verifyStoredAccess({ signal: controller.signal });
      if (!controller.signal.aborted && accessRequest.current === controller) {
        setAccessMessage(result.message);
        setAccessDetail(result.detail || result.message);
        setAccessState(result.status);
        if(result.status==='verified')window.dispatchEvent(new Event('depo:access-verified'));
      }
      if (accessRequest.current === controller && interactive && result.status === 'reconnect_required' && (!controller.signal.aborted || wasBrowserSessionExpired())) openAccess();
    } catch { if (!controller.signal.aborted && accessRequest.current === controller) { setAccessState('unverified'); setAccessMessage('Access could not be verified. Try again.'); } }
    finally {
      clearTimeout(timeout);
      if (accessRequest.current === controller) {
        accessRequest.current = null; setVerifyingAccess(false);
        if (controller.signal.aborted) { setAccessState('unverified'); setAccessMessage('Verification timed out. Retry when services are reachable.'); }
      }
    }
  };
  useEffect(() => {
    const rejected = () => {
      setAccessState('reconnect_required');
      accessRequest.current?.abort(); accessRequest.current = null; setVerifyingAccess(false);
      setAccessMessage('A service rejected the current access. Revalidate access to check service configuration or reconnect; background jobs are retained.');
    };
    window.addEventListener('depo:access-rejected', rejected);
    return () => window.removeEventListener('depo:access-rejected', rejected);
  }, []);
  useEffect(() => {
    const changed = event => { accessRequest.current?.abort();accessRequest.current=null;setVerifyingAccess(false);setAccessState('unverified'); setApiAccessConfigured(Boolean(getServiceAuthToken())); setAccessRevision(value => value + 1); setAccessMessage(event.type === 'depo:session-expired' || wasBrowserSessionExpired() ? EXPIRED_ACCESS_MESSAGE : ''); onServiceAuthChange?.(); };
    window.addEventListener('depo:credentials-changed', changed);
    window.addEventListener('depo:credentials-cleared', changed);
    window.addEventListener('depo:session-expired', changed);
    window.addEventListener('depo:session-replaced', changed);
    return () => { window.removeEventListener('depo:credentials-changed', changed); window.removeEventListener('depo:credentials-cleared', changed); window.removeEventListener('depo:session-expired', changed);window.removeEventListener('depo:session-replaced', changed); };
  }, [onServiceAuthChange]);
  // Verify the current session on load/replacement instead of leaving a valid
  // connection labelled unverified until the user presses Revalidate.
  const verifyCurrentAccess = useRef(revalidateAccess);
  verifyCurrentAccess.current = revalidateAccess;
  useEffect(() => {
    if (apiAccessConfigured) void verifyCurrentAccess.current({ interactive: false });
  }, [apiAccessConfigured, accessRevision]);
  useEffect(() => {
    document.documentElement.dataset.ixTheme = 'classic';
    document.documentElement.dataset.ixColorSchema = colorSchema;
    document.documentElement.style.colorScheme = colorSchema;
    try { window.localStorage.setItem(THEME_STORAGE_KEY, colorSchema); } catch (_error) { /* optional preference */ }
  }, [colorSchema]);
  useEffect(() => {
    const observer = new MutationObserver(() => {
      const next = document.documentElement.dataset.ixColorSchema;
      if (next === 'dark' || next === 'light') setColorSchema(next);
    });
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-ix-color-schema'] });
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    const target = document.getElementById(showChat ? 'depo-chat-drawer' : 'depo-chat-toggle');
    target?.focus?.();
  }, [showChat]);

  const statusVariant = serviceStatus === 'online'
    ? 'success'
    : serviceStatus === 'degraded'
      ? 'warning'
      : serviceStatus === 'offline'
        ? 'alarm'
        : 'neutral';
  const statusLabel = serviceStatus === 'online'
    ? 'Online'
    : serviceStatus === 'degraded'
      ? 'Degraded'
      : serviceStatus === 'offline'
        ? 'Unavailable'
        : 'Checking';

  // An unrecognized link must not silently load another workspace and its data.
  const requestedPage = routeHash.startsWith('#/') ? routeHash.slice(2).split(/[/?]/)[0].trim().toLowerCase() : '';
  const unrecognized = Boolean(requestedPage) && !pageAliases[requestedPage];
  return (
    <>
      <a href="#main-content" className="skip-link" onClick={event => { event.preventDefault(); document.getElementById('main-content')?.focus(); }}>Skip to main content</a>
      <IxApplication theme="classic" colorSchema={colorSchema}>
        <IxApplicationHeader name={BRAND.name}>
          <div className="depo-app-mark" aria-label={BRAND.name}>{BRAND.mark}</div>
          <IxBadge type="label" variant={statusVariant} label={statusLabel} role="status" aria-live="polite" />
          <IxButton
            type="button"
            variant="tertiary"
            onClick={openAccess}
            aria-label="Configure API access"
          >
            {accessState === 'reconnect_required' ? 'API access needs attention' : accessState === 'verified' ? 'API access verified' : apiAccessConfigured ? 'API access not verified' : 'API access'}
          </IxButton>
          <IxButton type="button" variant="tertiary" disabled={verifyingAccess} onClick={revalidateAccess} aria-label="Revalidate or reconnect API access">
            {verifyingAccess ? 'Checking access…' : apiAccessConfigured ? 'Revalidate access' : 'Reconnect access'}
          </IxButton>
          <IxButton
            id="depo-chat-toggle"
            type="button"
            variant="tertiary"
            icon="info"
            onClick={onToggleChat}
            aria-label="Toggle Knowledge Companion"
            aria-expanded={showChat}
            aria-controls="depo-chat-drawer"
          >
            Chat
          </IxButton>
          <IxButton
            type="button"
            variant="tertiary"
            onClick={() => setColorSchema((current) => current === 'dark' ? 'light' : 'dark')}
            aria-label={`Use ${colorSchema === 'dark' ? 'light' : 'dark'} theme`}
            aria-pressed={colorSchema === 'dark'}
          >
            {colorSchema === 'dark' ? 'Light' : 'Dark'}
          </IxButton>
          <IxAvatar initials="DT" aria-label="Digital Thread workspace" />
        </IxApplicationHeader>

        {/* Keep the desktop menu breakpoint explicit. IX recalculates overflow
            while custom elements hydrate; an implicit breakpoint can trigger
            its scroll handler before the menu items container exists. */}
        <IxMenu aria-label="Application navigation" breakpoint="lg" enableToggleTheme={false}>
          {navigationItems.filter(item=>item.id==='home').map((item) => (
            <IxMenuItem
              key={item.id}
              icon={item.icon}
              active={item.id === activePage}
              onPointerEnter={()=>prefetchPage(item.id)}
              onFocus={()=>prefetchPage(item.id)}
              onClick={(event) => {
                event.preventDefault();
                if (item.id === 'home') onHome();
                else onPageChange(item.id);
              }}
            >
              {item.label}
            </IxMenuItem>
          ))}
          {navigationGroups.map(group=><IxMenuCategory key={group.label} label={group.label} icon={group.items[0].icon}>
            {group.items.map(item=><IxMenuItem key={item.id} icon={item.icon} active={item.id===activePage}
              onPointerEnter={()=>prefetchPage(item.id)} onFocus={()=>prefetchPage(item.id)}
              onClick={event=>{event.preventDefault();onPageChange(item.id);}}>{item.label}</IxMenuItem>)}
          </IxMenuCategory>)}
        </IxMenu>

        <IxContent id="main-content" tabIndex={-1} className="depo-ix-content">

          <div className={`depo-ix-page${showChat && rightDrawer && !chatExpanded ? ' depo-ix-page--with-chat' : ''}`}>
            <div aria-live="polite" className="depo-alert depo-access-status" title={accessDetail || undefined}>{accessMessage || 'Application access status'}</div>
            <WorkspaceBreadcrumbs page={activePage} label={unrecognized ? 'Workspace not found' : pageLabel(activePage)} />
            <IxContentHeader
              headerTitle={unrecognized ? 'Workspace not found' : pageLabel(activePage)}
              headerSubtitle={activePage === 'home' && !unrecognized ? 'Digital thread workspace' : undefined}
              hasBackButton={false}
              variant="primary"
            />
            <div className="depo-ix-page__body" tabIndex={0} role="region" aria-label="Page content">{unrecognized
              ? <div role="alert">This workspace link is not recognized: <code>{requestedPage}</code>. <a href="#/home">Go to Home</a> or choose a workspace from navigation.</div>
              : <><RunRecoveryNotice />{children}</>}</div>
          </div>
          {rightDrawer && (
            <aside id="depo-chat-drawer" className={`depo-ix-drawer${chatExpanded ? ' depo-ix-drawer--expanded' : ''}`} aria-label="Knowledge Companion" hidden={!showChat} tabIndex={-1}>
              <div className="depo-ix-drawer__header">
                <strong>Knowledge Companion</strong>
                <button type="button" aria-label="Expand Knowledge Companion" aria-pressed={chatExpanded} onClick={() => setChatExpanded(value => !value)}>{chatExpanded ? 'Compact' : 'Expand'}</button>
                <button type="button" className="depo-ix-drawer__close" onClick={onToggleChat} aria-label="Close Knowledge Companion">×</button>
              </div>
              <div className="depo-ix-drawer__body">{rightDrawer}</div>
            </aside>
          )}
        </IxContent>
      </IxApplication>
    </>
  );
}
