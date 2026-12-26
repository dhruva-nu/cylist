"""Agents: the named ways of working a project has written down, and who has what."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult
from pydantic import Field

from cylist_mcp import resolve
from cylist_mcp.client import Api, every
from cylist_mcp.tools.common import ProjectRef, TaskRef, as_tool_result, project_of


def register(server: MCPServer, client: Api) -> None:
    @server.tool(
        name="list_agents",
        description=(
            "List the agents defined on a project — 'Reviewer', 'Backend coder' — "
            "each with its prompt, the actions it is allowed and how much open "
            "work it has. These are definitions a card can be given to with "
            "set_task_agent, not running sessions: get_task's 'agent_sessions' "
            "says who is on a card right now."
        ),
    )
    async def list_agents(project: ProjectRef) -> CallToolResult:
        async def call() -> dict[str, Any]:
            return {"agents": await every(client, f"/projects/{project}/agents")}

        return await as_tool_result(call)

    @server.tool(
        name="set_task_agent",
        description=(
            "Give a card or sub-task to one of its project's agents, or take it "
            "off the one it is with by passing no agent. It is then to be worked "
            "under that agent's prompt and within its actions. The assignee is "
            "unchanged: a person still owns the work. This starts nothing by "
            "itself; 'cylist run ATL-41' does. Returns the task."
        ),
    )
    async def set_task_agent(
        task: TaskRef,
        agent: Annotated[
            str | None,
            Field(description="The agent's name or id. Omit to take the card off its agent."),
        ] = None,
    ) -> CallToolResult:
        async def call() -> dict[str, Any]:
            new_agent_id: str | None = None
            if agent:
                current = await client.get(f"/tasks/{task}")
                new_agent_id = await resolve.agent_id(client, project_of(current), agent)
            return {"task": await client.patch(f"/tasks/{task}", {"agent_id": new_agent_id})}

        return await as_tool_result(call)
