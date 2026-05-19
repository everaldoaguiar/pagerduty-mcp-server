from datetime import datetime
from typing import Any

from mcp.server.fastmcp import Context

from pagerduty_mcp.client import get_client
from pagerduty_mcp.models import (
    MAX_RESULTS,
    Incident,
    IncidentCreateRequest,
    IncidentManageRequest,
    IncidentResponderRequest,
    IncidentResponderRequestResponse,
    ListResponseModel,
    MCPContext,
    UserReference,
)
from pagerduty_mcp.tools.users import get_user_data
from pagerduty_mcp.utils import paginate


def list_incidents(
    statuses: list[str] | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    user_ids: list[str] | None = None,
    service_ids: list[str] | None = None,
    teams_ids: list[str] | None = None,
    urgencies: list[str] | None = None,
    sort_by: list[str] | None = None,
    request_scope: str | None = None,
    limit: int | None = None,
) -> ListResponseModel[Incident]:
    """List incidents with optional filtering.

    Args:
        statuses: Filter by status (triggered, acknowledged, resolved)
        since: Filter incidents since a specific date
        until: Filter incidents until a specific date
        user_ids: Filter by user IDs
        service_ids: Filter by service IDs
        teams_ids: Filter by team IDs
        urgencies: Filter by urgency (high, low)
        sort_by: Sort fields and directions (e.g. ['created_at:desc'])
        request_scope: 'all', 'teams' (my teams), or 'assigned' (assigned to me)
        limit: Max results to return

    Returns:
        List of incidents matching the query parameters
    """
    params: dict[str, Any] = {}
    if statuses:
        params["statuses[]"] = statuses
    if since:
        params["since"] = since.isoformat()
    if until:
        params["until"] = until.isoformat()
    if service_ids:
        params["service_ids[]"] = service_ids
    if teams_ids:
        params["teams_ids[]"] = teams_ids
    if user_ids:
        params["user_ids[]"] = user_ids
    if urgencies:
        params["urgencies[]"] = urgencies
    if sort_by:
        params["sort_by"] = ",".join(sort_by)

    user_data = get_user_data()
    if request_scope == "assigned":
        params["user_ids[]"] = [user_data.id]
    elif request_scope == "teams":
        user_team_ids = [team.id for team in user_data.teams]
        params["teams_ids[]"] = user_team_ids

    response = paginate(client=get_client(), entity="incidents",
                        params=params, maximum_records=limit or MAX_RESULTS)
    incidents = [Incident(**incident) for incident in response]
    return ListResponseModel[Incident](response=incidents)


def get_incident(incident_id: str) -> Incident:
    """Get a specific incident.

    Args:
        incident_id: The ID or number of the incident to retrieve.

    Returns:
        Incident details
    """
    response = get_client().rget(f"/incidents/{incident_id}")
    return Incident.model_validate(response)


def create_incident(create_model: IncidentCreateRequest) -> Incident:
    """Create an incident.

    Returns:
        The created incident
    """
    response = get_client().rpost("/incidents", json=create_model.model_dump(exclude_none=True))

    return Incident.model_validate(response)


def _generate_manage_request(incident_ids: list[str]):
    incident_references = []
    for incident_id in incident_ids:
        incident_references.append(
            {
                "type": "incident_reference",
                "id": incident_id,
            }
        )
    return {"incidents": incident_references}


def _update_manage_request(request: dict, field_name: str, field_value: Any):
    for incident_reference in request["incidents"]:
        incident_reference[field_name] = field_value

    return request


def _reassign_incident(incident_ids: list[str], assignee: UserReference):
    request_payload = _generate_manage_request(incident_ids)
    assignment_data = [
        {
            "at": datetime.now().isoformat(),
            "assignee": {
                "type": "user_reference",
                "id": assignee.id,
            },
        }
    ]
    request_payload = _update_manage_request(request_payload, "assignments", assignment_data)

    return get_client().rput("/incidents", json=request_payload)


def _change_incident_status(incident_ids: list[str], status: str):
    request_payload = _generate_manage_request(incident_ids)
    request_payload = _update_manage_request(request_payload, "status", status)

    return get_client().rput("/incidents", json=request_payload)


def _change_incident_urgency(incident_ids: list[str], urgency: str):
    request_payload = _generate_manage_request(incident_ids)
    request_payload = _update_manage_request(request_payload, "urgency", urgency)

    return get_client().rput("/incidents", json=request_payload)


def _escalate_incident(incident_ids: list[str], level: int):
    request_payload = _generate_manage_request(incident_ids)
    request_payload = _update_manage_request(request_payload, "escalation_level", level)

    return get_client().rput("/incidents", json=request_payload)


# TODO: Currently only supporting managing a single incident at a time.
# consider refactoring to support multiple incidents in the future.
def manage_incidents(
    manage_request: IncidentManageRequest,
) -> ListResponseModel[Incident]:
    """Manage one or more incidents by changing its status, urgency, assignment, or escalation level.

    Use this tool when you want to bulk update incidents.

    Args:
        manage_request: The request model containing the incident IDs and the fields to update
            (status, urgency, assignment, escalation level)

    Returns:
        The updated incident
    """
    response = None
    if manage_request.status:
        response = _change_incident_status(manage_request.incident_ids, manage_request.status)
    if manage_request.urgency:
        response = _change_incident_urgency(manage_request.incident_ids, manage_request.urgency)
    if manage_request.assignement:
        response = _reassign_incident(manage_request.incident_ids, manage_request.assignement)
    if manage_request.escalation_level:
        response = _escalate_incident(manage_request.incident_ids, manage_request.escalation_level)

    # TODO: Reconsider approach - We're overwriting the response
    if response:
        incidents = [Incident(**incident) for incident in response]
        return ListResponseModel[Incident](response=incidents)
    return ListResponseModel[Incident](response=[])


def add_responders(
    incident_id: str, request: IncidentResponderRequest, ctx: Context
) -> IncidentResponderRequestResponse | str:
    """Add responders to an incident.

    Args:
        incident_id: The ID of the incident to add responders to
        request: The responder request data containing user IDs and optional message
        ctx: The context containing the request information

    Returns:
        Details of the responder request
    """
    context_info: MCPContext = ctx.request_context.lifespan_context
    if context_info.user is None:
        return "Cannot add responders with account level auth. Please provide a user token."

    requester_id = context_info.user.id
    request.requester_id = requester_id

    response = get_client().rpost(f"/incidents/{incident_id}/responder_requests", json=request.model_dump())
    if type(response) is dict and "responder_request" in response:
        # If the response is a dict with a responder_request key, return the model
        return IncidentResponderRequestResponse.model_validate(response["responder_request"])
    return "Unexpected response format: " + str(response)
