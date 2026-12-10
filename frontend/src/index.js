import './app/storageKeyMigration'; // must run before any module reads browser storage
import React from 'react';
import ReactDOM from 'react-dom/client';
import '@siemens/ix/dist/siemens-ix/siemens-ix.css';
import { IxApplicationContext } from '@siemens/ix-react';
import './index.css';
import App from './App';
import { startPerformanceProbe } from './app/performanceProbe';
import { installStaleBuildReload } from './app/staleBuildReload';
installStaleBuildReload();
void startPerformanceProbe();

const root = ReactDOM.createRoot(document.getElementById('root'));
root.render(
    <IxApplicationContext>
      <App />
    </IxApplicationContext>
);
