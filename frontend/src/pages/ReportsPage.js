import React from 'react';
import useRouteView from '../app/useRouteView';
import DataWorkspace from '../Components/DataWorkspace';
import MemoryInsights from '../Components/MemoryInsights';
import ReportingReplica from '../Components/ReportingReplica';
import ReportsTab from '../Components/ReportsTab';
import MemoryRecords from '../Components/MemoryRecords';
import GraphAnalyticsPage from './GraphAnalyticsPage';

const TABS = [{ id: 'insights', label: 'What EIF has learned' }, { id: 'memory', label: 'Past questions' }, { id: 'graph-analytics', label: 'Record connections' },
  { id: 'engineering', label: 'Loaded engineering data' }, { id: 'reporting', label: 'Reporting datasets' }];
const REPORT_VIEWS = TABS.map(tab => tab.id);

export default function ReportsPage({ searchResults, chatResults, graphData }) {
  const [view, setView] = useRouteView(REPORT_VIEWS, 'insights', undefined, '#/reports');
  return (
    <div className="eif-page">
      <DataWorkspace label="Memory insights" tabs={TABS} active={view} onChange={setView}>{{
        insights: <MemoryInsights />, memory: <MemoryRecords />,
        'graph-analytics': view === 'graph-analytics' ? <GraphAnalyticsPage embedded /> : null,
        engineering: view === 'engineering' ? <ReportsTab searchResults={searchResults} chatResults={chatResults} graphData={graphData} /> : null,
        reporting: view === 'reporting' ? <ReportingReplica /> : null,
      }}</DataWorkspace>
    </div>
  );
}
