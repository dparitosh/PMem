import React, { useCallback, useState } from 'react';
import { IxButton } from '@siemens/ix-react';
import agenticAPI from '../services/agenticApi';
import { apiErrorMessage } from '../utils/apiErrorMessage';
import { widgetCardStyle, widgetColors } from '../widgets/widgetStyles';

const OUTCOME_COLOR = { PASS: widgetColors.ok, WARN: widgetColors.warn, FAIL: widgetColors.danger };

// Admin "Check agents": the end-to-end Windchill agent check (same as Check-EIF-Agents.cmd), read only.
export default function AgentCheckPanel() {
  const [report, setReport] = useState(null);
  const [error, setError] = useState('');
  const [running, setRunning] = useState(false);

  const run = useCallback(async () => {
    setRunning(true);
    setError('');
    try {
      const res = await agenticAPI.changeIntelligence.agentCheck();
      setReport(res.data);
    } catch (err) {
      setReport(null);
      setError(apiErrorMessage(err, 'The agent check could not run.'));
    } finally {
      setRunning(false);
    }
  }, []);

  const counts = report?.counts || {};
  return (
    <section aria-label="Agent check" style={{ ...widgetCardStyle, padding: 16, marginBottom: 16 }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <h3 style={{ margin: 0, fontSize: 16, color: widgetColors.text }}>Windchill agents check</h3>
          <p style={{ margin: '4px 0 0', fontSize: 13, color: widgetColors.muted }}>
            Checks every step: settings, Windchill, trigger states, poller, agent outcomes, EIF services, language model and lessons.
            Read only: it runs no agent and writes nothing to Windchill.
          </p>
        </div>
        <IxButton onClick={run} disabled={running} data-testid="agent-check-run">
          {running ? 'Checking…' : 'Check agents'}
        </IxButton>
      </div>
      {error && <p role="alert" style={{ color: widgetColors.danger, marginTop: 12 }}>{error}</p>}
      {report && (
        <div style={{ marginTop: 12 }}>
          <p style={{ margin: '0 0 8px', fontSize: 13, color: report.failed ? widgetColors.danger : widgetColors.ok }} data-testid="agent-check-summary">
            {counts.PASS || 0} passed, {counts.WARN || 0} warnings, {counts.FAIL || 0} failed · checked {report.checked_at}
          </p>
          <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 13 }}>
            <thead>
              <tr style={{ textAlign: 'left', color: widgetColors.muted }}>
                <th style={{ padding: '4px 8px', width: 70 }}>Result</th>
                <th style={{ padding: '4px 8px', width: 190 }}>Step</th>
                <th style={{ padding: '4px 8px' }}>Detail</th>
              </tr>
            </thead>
            <tbody>
              {report.rows.map((row, index) => (
                <tr key={`${row.hop}-${index}`} style={{ borderTop: `1px solid ${widgetColors.border}` }}>
                  <td style={{ padding: '4px 8px', fontWeight: 600, color: OUTCOME_COLOR[row.outcome] || widgetColors.text }}>{row.outcome}</td>
                  <td style={{ padding: '4px 8px' }}>{row.hop}</td>
                  <td style={{ padding: '4px 8px', wordBreak: 'break-word' }}>{row.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
