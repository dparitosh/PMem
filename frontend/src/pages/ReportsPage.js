import React from 'react';
import useRouteView from '../app/useRouteView';
import DataWorkspace from '../Components/DataWorkspace';
import DecisionMemory from '../Components/DecisionMemory';
import ShortTermMemory from '../Components/ShortTermMemory';
import LongTermMemory from '../Components/LongTermMemory';
import MemoryRecords from '../Components/MemoryRecords';

const TABS = [{ id: 'decisions', label: 'Decision memory' }, { id: 'short-term', label: 'Short-term memory' },
  { id: 'long-term', label: 'Long-term memory' }, { id: 'memory', label: 'Past questions' }];
const REPORT_VIEWS = TABS.map(tab => tab.id);

export default function ReportsPage() {
  const [view, setView] = useRouteView(REPORT_VIEWS, 'decisions', undefined, '#/reports');
  return (
    <div className="eif-page">
      <DataWorkspace label="Memory insights" tabs={TABS} active={view} onChange={setView}>{{
        decisions: <DecisionMemory />,
        'short-term': view === 'short-term' ? <ShortTermMemory /> : null,
        'long-term': view === 'long-term' ? <LongTermMemory /> : null,
        memory: <MemoryRecords />,
      }}</DataWorkspace>
    </div>
  );
}
