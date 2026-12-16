import React from 'react';
import {vi} from 'vitest';
import {render,screen,fireEvent,act} from '@testing-library/react';
import ReportsPage from './ReportsPage';
vi.mock('../Components/DecisionMemory',()=>({default:()=> <p>Decision records</p>}));
vi.mock('../Components/ShortTermMemory',()=>({default:()=> <p>Recent conversation</p>}));
vi.mock('../Components/LongTermMemory',()=>({default:()=> <p>Lessons and mappings</p>}));
vi.mock('../Components/MemoryRecords',()=>({default:()=> <p>Saved memory records</p>}));
beforeEach(()=>window.history.replaceState(null,'','#/reports'));
test('shows the four memories, opens on decision memory and keeps the chosen view',async()=>{
 const page=render(<ReportsPage/>);
 expect(screen.getAllByRole('tab').map(tab=>tab.textContent)).toEqual(['Decision memory','Short-term memory','Long-term memory','Past questions']);
 expect(screen.getByText('Decision records')).toBeVisible();
 fireEvent.click(screen.getByRole('tab',{name:'Long-term memory'}));
 expect(window.location.hash).toContain('view=long-term');page.unmount();render(<ReportsPage/>);
 expect(screen.getByText('Lessons and mappings')).toBeVisible();
 await act(async()=>{window.history.replaceState(null,'','#/reports?view=short-term');window.dispatchEvent(new PopStateEvent('popstate'));});
 expect(screen.getByText('Recent conversation')).toBeVisible();
});
test('old links to removed views open decision memory',()=>{
 for(const view of ['graph-analytics','reporting','insights','engineering']){
  window.history.replaceState(null,'','#/reports?view='+view);const page=render(<ReportsPage/>);
  expect(screen.getByRole('tab',{name:'Decision memory'})).toHaveAttribute('aria-selected','true');page.unmount();
 }
});
