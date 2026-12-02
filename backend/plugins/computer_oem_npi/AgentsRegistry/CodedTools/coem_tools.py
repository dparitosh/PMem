"""IIF-callable HTTP tool; host registration is explicit."""


def invoke_coem_tool(tool: str, payload: dict) -> dict:
    from computer_oem_npi.registration import invoke
    return invoke(tool, payload)
