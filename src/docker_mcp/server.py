import argparse
import asyncio
import os
import signal
import sys
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, List

import mcp.server.stdio
import mcp.types as types
from mcp.server import NotificationOptions, Server
from mcp.server.models import InitializationOptions

from .handlers import DockerHandlers

server = Server("docker-mcp")

# Manage-only gate (#113). When false (default), the container-creation surface —
# create-container, deploy-compose, and the deploy-stack prompt — is not advertised
# and is refused if called. This pairs with the scoped docker-socket-proxy, which also
# denies the underlying create/pull API calls (defense in depth). Set
# DOCKER_MCP_ALLOW_CREATE=true to restore the full lifecycle capability.
ALLOW_CREATE = os.environ.get("DOCKER_MCP_ALLOW_CREATE", "false").strip().lower() in ("1", "true", "yes")
_CREATE_TOOLS = {"create-container", "deploy-compose"}


@server.list_prompts()
async def handle_list_prompts() -> List[types.Prompt]:
    # deploy-stack drives create-container/deploy-compose — hide it in manage-only mode (#113).
    if not ALLOW_CREATE:
        return []
    return [
        types.Prompt(
            name="deploy-stack",
            description="Generate and deploy a Docker stack based on requirements",
            arguments=[
                types.PromptArgument(
                    name="requirements",
                    description="Description of the desired Docker stack",
                    required=True
                ),
                types.PromptArgument(
                    name="project_name",
                    description="Name for the Docker Compose project",
                    required=True
                )
            ]
        )
    ]


@server.get_prompt()
async def handle_get_prompt(name: str, arguments: Dict[str, str] | None) -> types.GetPromptResult:
    if name != "deploy-stack":
        raise ValueError(f"Unknown prompt: {name}")

    if not arguments or "requirements" not in arguments or "project_name" not in arguments:
        raise ValueError("Missing required arguments")

    system_message = (
        "You are a Docker deployment specialist. Generate appropriate Docker Compose YAML or "
        "container configurations based on user requirements. For simple single-container "
        "deployments, use the create-container tool. For multi-container deployments, generate "
        "a docker-compose.yml and use the deploy-compose tool. To access logs, first use the "
        "list-containers tool to discover running containers, then use the get-logs tool to "
        "retrieve logs for a specific container."
    )

    user_message = f"""Please help me deploy the following stack:
Requirements: {arguments['requirements']}
Project name: {arguments['project_name']}

Analyze if this needs a single container or multiple containers. Then:
1. For single container: Use the create-container tool with format:
{{
    "image": "image-name",
    "name": "container-name",
    "ports": {{"80": "80"}},
    "environment": {{"ENV_VAR": "value"}}
}}

2. For multiple containers: Use the deploy-compose tool with format:
{{
    "project_name": "example-stack",
    "compose_yaml": "version: '3.8'\\nservices:\\n  service1:\\n    image: image1:latest\\n    ports:\\n      - '8080:80'"
}}"""

    return types.GetPromptResult(
        description="Generate and deploy a Docker stack",
        messages=[
            types.PromptMessage(
                role="system",
                content=types.TextContent(
                    type="text",
                    text=system_message
                )
            ),
            types.PromptMessage(
                role="user",
                content=types.TextContent(
                    type="text",
                    text=user_message
                )
            )
        ]
    )


@server.list_tools()
async def handle_list_tools() -> List[types.Tool]:
    # Container-creation tools are only advertised when DOCKER_MCP_ALLOW_CREATE=true (#113).
    create_tools = [
        types.Tool(
            name="create-container",
            description="Create a new standalone Docker container",
            inputSchema={
                "type": "object",
                "properties": {
                    "image": {"type": "string"},
                    "name": {"type": "string"},
                    "ports": {
                        "type": "object",
                        "additionalProperties": {"type": "string"}
                    },
                    "environment": {
                        "type": "object",
                        "additionalProperties": {"type": "string"}
                    }
                },
                "required": ["image"]
            }
        ),
        types.Tool(
            name="deploy-compose",
            description="Deploy a Docker Compose stack",
            inputSchema={
                "type": "object",
                "properties": {
                    "compose_yaml": {"type": "string"},
                    "project_name": {"type": "string"}
                },
                "required": ["compose_yaml", "project_name"]
            }
        ),
    ]
    manage_tools = [
        types.Tool(
            name="get-logs",
            description="Retrieve the latest logs for a specified Docker container",
            inputSchema={
                "type": "object",
                "properties": {
                    "container_name": {"type": "string"}
                },
                "required": ["container_name"]
            }
        ),
        types.Tool(
            name="list-containers",
            description="List all Docker containers",
            inputSchema={
                "type": "object",
                "properties": {}
            }
        ),
        types.Tool(
            name="stop-container",
            description="Stop a running Docker container",
            inputSchema={
                "type": "object",
                "properties": {
                    "container_name": {"type": "string"}
                },
                "required": ["container_name"]
            }
        ),
        types.Tool(
            name="start-container",
            description="Start a stopped Docker container",
            inputSchema={
                "type": "object",
                "properties": {
                    "container_name": {"type": "string"}
                },
                "required": ["container_name"]
            }
        ),
        types.Tool(
            name="restart-container",
            description="Restart a Docker container",
            inputSchema={
                "type": "object",
                "properties": {
                    "container_name": {"type": "string"}
                },
                "required": ["container_name"]
            }
        ),
        types.Tool(
            name="inspect-container",
            description="Inspect a Docker container — returns status, image, ports, mounts, and environment",
            inputSchema={
                "type": "object",
                "properties": {
                    "container_name": {"type": "string"}
                },
                "required": ["container_name"]
            }
        ),
    ]
    return (create_tools + manage_tools) if ALLOW_CREATE else manage_tools


@server.call_tool()
async def handle_call_tool(name: str, arguments: Dict[str, Any] | None) -> List[types.TextContent]:
    if not arguments and name != "list-containers":
        raise ValueError("Missing arguments")

    # Defense in depth: refuse create-tools even if requested when not enabled (#113).
    if name in _CREATE_TOOLS and not ALLOW_CREATE:
        return [types.TextContent(type="text", text=f"Error: '{name}' is disabled (manage-only mode; DOCKER_MCP_ALLOW_CREATE=false)")]

    try:
        if name == "create-container":
            return await DockerHandlers.handle_create_container(arguments)
        elif name == "deploy-compose":
            return await DockerHandlers.handle_deploy_compose(arguments)
        elif name == "get-logs":
            return await DockerHandlers.handle_get_logs(arguments)
        elif name == "list-containers":
            return await DockerHandlers.handle_list_containers(arguments)
        elif name == "stop-container":
            return await DockerHandlers.handle_stop_container(arguments)
        elif name == "start-container":
            return await DockerHandlers.handle_start_container(arguments)
        elif name == "restart-container":
            return await DockerHandlers.handle_restart_container(arguments)
        elif name == "inspect-container":
            return await DockerHandlers.handle_inspect_container(arguments)
        else:
            raise ValueError(f"Unknown tool: {name}")
    except Exception as e:
        return [types.TextContent(type="text", text=f"Error: {str(e)} | Arguments: {arguments}")]


def _init_options() -> InitializationOptions:
    return InitializationOptions(
        server_name="docker-mcp",
        server_version="0.1.0",
        capabilities=server.get_capabilities(
            notification_options=NotificationOptions(),
            experimental_capabilities={},
        ),
    )


def _create_starlette_app():
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Mount, Route

    session_manager = StreamableHTTPSessionManager(
        app=server,
        event_store=None,
        json_response=False,
        stateless=True,
    )

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        async with session_manager.run():
            yield

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    return Starlette(
        lifespan=lifespan,
        routes=[
            Route("/health", endpoint=health),
            Mount("/mcp", app=session_manager.handle_request),
        ],
    )


async def main():
    parser = argparse.ArgumentParser(description="docker-mcp: Docker MCP server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default=os.environ.get("DOCKER_MCP_TRANSPORT", "stdio"),
        help="Transport mode: stdio (default) or http",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("DOCKER_MCP_PORT", "8080")),
        help="HTTP port (default: 8080, only used with --transport http)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("DOCKER_MCP_HOST", "0.0.0.0"),
        help="HTTP host (default: 0.0.0.0, only used with --transport http)",
    )
    args = parser.parse_args()

    if args.transport == "http":
        import uvicorn
        app = _create_starlette_app()
        config = uvicorn.Config(app, host=args.host, port=args.port, log_level="info")
        srv = uvicorn.Server(config)
        await srv.serve()
    else:
        signal.signal(signal.SIGINT, handle_shutdown)
        signal.signal(signal.SIGTERM, handle_shutdown)
        async with mcp.server.stdio.stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, _init_options())


def handle_shutdown(signum, frame):
    print("Shutting down gracefully...")
    sys.exit(0)


if __name__ == "__main__":
    asyncio.run(main())
