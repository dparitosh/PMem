import React from 'react';

export default function KpiStrip({ items = [] }) {
  return (
    <div className="eif-kpi-strip">
      {items.map((item) => (
        <div className="eif-kpi-cell" key={item.label}>
          <div className="eif-kpi-cell__label">{item.label}</div>
          <div className="eif-kpi-cell__value">{item.value ?? '-'}</div>
        </div>
      ))}
    </div>
  );
}
