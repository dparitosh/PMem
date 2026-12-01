"""IIF_DT registrations for read-only KPI decision evidence."""
from llama_index.core.tools import FunctionTool
from AgentsRegistry.CodedTools.eif_dt_kpi import (
    eif_dt_list_kpi_marts, eif_dt_read_kpi_mart, eif_dt_read_kpi_rows,
)

kpi_marts_tool = FunctionTool.from_defaults(fn=eif_dt_list_kpi_marts)
kpi_mart_tool = FunctionTool.from_defaults(fn=eif_dt_read_kpi_mart)
kpi_rows_tool = FunctionTool.from_defaults(fn=eif_dt_read_kpi_rows)
