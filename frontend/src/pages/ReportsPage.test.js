import React from 'react';
import {vi} from 'vitest';
import {render,screen,fireEvent,act} from '@testing-library/react';
import ReportsPage from './ReportsPage';
vi.mock('./GraphAnalyticsPage',()=>({default:({embedded})=> <p>{embedded?'Embedded graph analytics':'Standalone graph analytics'}</p>}));
vi.mock('../Components/MemoryRecords',()=>({default:()=> <p>Saved memory records</p>}));
vi.mock('../Components/MemoryInsights',()=>({default:()=> <p>Learned insights</p>}));
vi.mock('../Components/ReportsTab',()=>({default:()=> <p>Engineering evidence reports</p>}));
beforeEach(()=>window.history.replaceState(null,'','#/reports'));
test('opens on what EIF has learned and keeps the chosen view across reload and browser history',async()=>{
 const page=render(<ReportsPage/>);
 expect(screen.getAllByRole('tab').map(tab=>tab.textContent)).toEqual(['What EIF has learned','Past questions','Record connections','Loaded engineering data','Reporting datasets']);
 expect(screen.getByText('Learned insights')).toBeVisible();
 fireEvent.click(screen.getByRole('tab',{name:'Loaded engineering data'}));
 expect(window.location.hash).toContain('view=engineering');page.unmount();render(<ReportsPage/>);
 expect(screen.getByText('Engineering evidence reports')).toBeVisible();
 await act(async()=>{window.history.replaceState(null,'','#/reports?view=memory');window.dispatchEvent(new PopStateEvent('popstate'));});
 expect(screen.getByText('Saved memory records')).toBeVisible();
});
test('the graph analytics deep link still opens its view',()=>{
 window.history.replaceState(null,'','#/reports?view=graph-analytics');render(<ReportsPage/>);
 expect(screen.getByRole('tab',{name:'Record connections'})).toHaveAttribute('aria-selected','true');
 expect(screen.getByText('Embedded graph analytics')).toBeVisible();
});
